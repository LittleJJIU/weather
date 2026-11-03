const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync } = require('esbuild')
const req = createRequire(path.resolve(__dirname, '../package.json'))
const axios = req('axios')
const { TOKEN1, TOKEN2, testToken, response } = require('./inspection-server-fixture.cjs')
let storage, pinia, redirects, events, identityHandler
global.window = { location: { pathname: '/agent/inspection', search: '?test=1', hash: '',
  replace: value => redirects.push(value) }, addEventListener: (name, handler) => events.set(name, handler),
  removeEventListener: name => events.delete(name) }
global.localStorage = { getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, String(value)), removeItem: key => storage.delete(key) }
axios.defaults.adapter = config => identityHandler(config)
const code = buildSync({ stdin: { contents: `export { createPinia,setActivePinia,disposePinia } from 'pinia';
  export { useAuthStore } from './src/store/auth'; export { handleRequestError } from './src/utils/request';
  export { jwtExpired, jwtExpiresAt } from './src/utils/authSession';`,
  resolveDir: path.resolve(__dirname, '..'), loader: 'ts' }, bundle: true, packages: 'external', platform: 'node', format: 'cjs', write: false }).outputFiles[0].text
const mod = { exports: {} }; new Function('require', 'module', 'exports', code)(req, mod, mod.exports)
const { createPinia, setActivePinia, disposePinia, useAuthStore, handleRequestError, jwtExpired } = mod.exports
beforeEach(() => {
  storage = new Map([['token', TOKEN1]]); redirects = []; events = new Map()
  identityHandler = async config => response(config, { id: config.headers.Authorization === 'Bearer ' + TOKEN2 ? 2 : 1, role: 'user' })
  pinia = createPinia(); setActivePinia(pinia)
})
afterEach(() => disposePinia(pinia))
const failure = token => ({ config: { headers: { Authorization: 'Bearer ' + token } }, response: { status: 401 } })

test('cached token is unverified until authoritative /auth/me succeeds', async () => {
  const auth = useAuthStore()
  assert.equal(auth.isAuthenticated, false); assert.equal(auth.user, null)
  assert.equal(await auth.ensureSession(), true); assert.equal(auth.isAuthenticated, true)
})
test('expired and malformed JWT cannot hydrate authentication', async () => {
  assert.equal(jwtExpired('not-a-token'), true)
  storage.set('token', testToken(1, Math.floor(Date.now() / 1000) - 1))
  const auth = useAuthStore()
  assert.equal(await auth.ensureSession(), false); assert.equal(auth.token, '')
  assert.equal(redirects.length, 1); assert.ok(redirects[0].includes('redirect='))
})
test('idle expiry timer logs out without waiting for another API request', async () => {
  const originalNow = Date.now, originalSet = global.setTimeout, originalClear = global.clearTimeout
  let now = 1700000000000, scheduled = []
  Date.now = () => now
  global.setTimeout = (fn, delay) => { const timer = { fn, delay, unref() {} }; scheduled.push(timer); return timer }
  global.clearTimeout = timer => { scheduled = scheduled.filter(value => value !== timer) }
  try {
    storage.set('token', testToken(1, Math.floor(now / 1000) + 2))
    const auth = useAuthStore(); await auth.ensureSession()
    assert.equal(auth.isAuthenticated, true)
    now += 2001; scheduled[0].fn()
    assert.equal(auth.token, ''); assert.equal(auth.user, null)
    assert.equal(storage.has('token'), false); assert.equal(redirects.length, 1)
  } finally { disposePinia(pinia); Date.now = originalNow; global.setTimeout = originalSet; global.clearTimeout = originalClear }
})
test('focus checks expiry and concurrent 401 redirects only once', async () => {
  const auth = useAuthStore(); await auth.ensureSession()
  await Promise.allSettled([handleRequestError(failure(TOKEN1)), handleRequestError(failure(TOKEN1))])
  assert.equal(auth.user, null); assert.equal(redirects.length, 1)
  assert.ok(redirects[0].includes(encodeURIComponent('/agent/inspection?test=1')))
})
test('tab activation detects expiry even when the browser delayed its timer', async () => {
  const auth = useAuthStore(); await auth.ensureSession()
  const original = Date.now
  try {
    Date.now = () => original() + 7200000
    events.get('focus')()
    assert.equal(auth.token, ''); assert.equal(redirects.length, 1)
  } finally { Date.now = original }
})
test('late old-token 401 cannot log out a newly verified account', async () => {
  const auth = useAuthStore(); await auth.ensureSession()
  storage.set('token', TOKEN2); auth.token = TOKEN2; await auth.ensureSession()
  await handleRequestError(failure(TOKEN1)).catch(() => {})
  assert.equal(auth.token, TOKEN2); assert.equal(auth.user.id, 2); assert.equal(redirects.length, 0)
})
test('late identity response is ignored after account switches', async () => {
  let finish
  identityHandler = config => config.headers.Authorization === 'Bearer ' + TOKEN1
    ? new Promise(resolve => { finish = () => resolve(response(config, { id: 1 })) })
    : Promise.resolve(response(config, { id: 2 }))
  const auth = useAuthStore(), old = auth.ensureSession()
  await new Promise(resolve => setImmediate(resolve))
  storage.set('token', TOKEN2); auth.token = TOKEN2; await auth.ensureSession(); finish(); await old
  assert.equal(auth.user.id, 2); assert.equal(auth.isAuthenticated, true)
})
test('verification outage does not authenticate cached identity or delete server history', async () => {
  identityHandler = async () => { throw { response: { status: 503 } } }
  storage.set('weather:inspection:ui:v2:user:1', '{"drafts":{"new":"保留草稿"}}')
  const auth = useAuthStore()
  assert.equal(await auth.ensureSession(), false); assert.equal(auth.isAuthenticated, false)
  auth.logout(); assert.ok(storage.get('weather:inspection:ui:v2:user:1').includes('保留草稿'))
})
