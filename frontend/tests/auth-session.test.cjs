const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync } = require('esbuild')
const req = createRequire(path.resolve(__dirname, '../package.json'))
const axios = req('axios')
const { response } = require('./inspection-server-fixture.cjs')
let storage, pinia, redirects, events, handler, refreshes, serial, revoked, calls
const token = (id = 1, seconds = 3600) => 'e30.' + Buffer.from(JSON.stringify({ sid: 'session-' + id,
  id, exp: Math.floor(Date.now() / 1000) + seconds, jti: ++serial })).toString('base64url') + '.sig'
global.window = { location: { pathname: '/agent/inspection', search: '?test=1', hash: '',
  replace: value => redirects.push(value) }, addEventListener: (name, handler) => events.set(name, handler),
  removeEventListener: name => events.delete(name) }
global.localStorage = { getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, String(value)), removeItem: key => storage.delete(key) }
axios.defaults.adapter = config => handler(config)
const code = buildSync({ stdin: { contents: `export { createPinia,setActivePinia,disposePinia } from 'pinia';
  export { useAuthStore } from './src/store/auth'; export { default as request, handleRequestError } from './src/utils/request';
  export { refreshAccessToken,writeToken } from './src/utils/authSession';`,
  resolveDir: path.resolve(__dirname, '..'), loader: 'ts' }, bundle: true, packages: 'external', platform: 'node', format: 'cjs', write: false }).outputFiles[0].text
const mod = { exports: {} }; new Function('require', 'module', 'exports', code)(req, mod, mod.exports)
const { createPinia, setActivePinia, disposePinia, useAuthStore, request, handleRequestError, refreshAccessToken, writeToken } = mod.exports
const fail = (config, status) => { throw { config, response: { status } } }
beforeEach(() => {
  serial = 0; storage = new Map([['token', token()]]); redirects = []; events = new Map(); refreshes = 0; revoked = false; calls = []
  handler = async config => {
    calls.push(config)
    if (config.url.endsWith('/refresh')) { refreshes++; if (revoked) fail(config, 401); return response(config, { access_token: token() }) }
    if (config.url.endsWith('/logout')) { revoked = true; return response(config, {}) }
    const identity = JSON.parse(Buffer.from(config.headers.Authorization.split('.')[1], 'base64url'))
    return response(config, { id: identity.id, role: 'user' })
  }
  pinia = createPinia(); setActivePinia(pinia)
})
afterEach(async () => { await new Promise(resolve => setImmediate(resolve)); disposePinia(pinia) })
const failure = (old, extra = {}) => ({ config: { url: '/business', headers: { Authorization: 'Bearer ' + old }, ...extra }, response: { status: 401 } })

test('bootstrap refreshes cookie session before authoritative me', async () => {
  const auth = useAuthStore(); assert.equal(auth.isAuthenticated, false)
  assert.equal(await auth.ensureSession(), true)
  assert.deepEqual(calls.map(c => c.url), ['/api/v1/auth/refresh', '/api/v1/auth/me'])
})
test('expired access silently restores instead of redirecting', async () => {
  storage.set('token', token(1, -1)); const auth = useAuthStore()
  assert.equal(await auth.ensureSession(), true); assert.equal(refreshes, 1); assert.equal(redirects.length, 0)
})
test('no stored access token restores HttpOnly cookie session', async () => {
  storage.delete('token'); const auth = useAuthStore()
  assert.equal(await auth.ensureSession(), true); assert.equal(auth.user.id, 1)
})
test('concurrent expired requests share one refresh and preserve request ids', async () => {
  storage.set('token', token(1, -1)); useAuthStore()
  await Promise.all(Array.from({length: 8}, (_, id) => request.post('/chat', { clientRequestId: 'id-' + id })))
  assert.equal(refreshes, 1); assert.equal(calls.filter(c => c.url === '/chat').length, 8)
  assert.equal(new Set(calls.filter(c => c.url === '/chat').map(c => JSON.parse(c.data).clientRequestId)).size, 8)
})
test('a proactive renewal timeout still allows an unexpired access token', async () => {
  const old = token(1, 30)
  storage.set('token', old)
  const original = handler
  handler = async config => {
    if (config.url.endsWith('/auth/refresh')) throw new axios.AxiosError('timeout', 'ECONNABORTED', config)
    return original(config)
  }
  await request.post('/api/v1/agent/chat', { clientRequestId: 'retry' })
  assert.equal(calls[0].headers.Authorization, 'Bearer ' + old)
  const expired = token(1, -1)
  storage.set('token', expired)
  await assert.rejects(request.post('/api/v1/agent/chat', {}), { code: 'ECONNABORTED' })
  assert.equal(calls.length, 1)
})
test('parallel 401s refresh once, retry once and never loop', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); refreshes = 0
  const original = handler; let attempts = 0
  handler = async config => { if (config.url === '/business') { attempts++; if (!config._authRetried) fail(config, 401) }; return original(config) }
  await Promise.all([request.get('/business'), request.get('/business')])
  assert.equal(refreshes, 1); assert.equal(attempts, 4); assert.equal(redirects.length, 0)
  handler = async config => { if (config.url === '/business') fail(config, 401); return original(config) }
  await assert.rejects(request.get('/business')); assert.equal(auth.token, ''); assert.equal(redirects.length, 1)
})
test('same session rotation keeps identity and stable session key', async () => {
  const auth = useAuthStore(); await auth.ensureSession()
  const identity = auth.user, key = auth.sessionKey, old = auth.token
  await refreshAccessToken(old)
  assert.notEqual(auth.token, old); assert.equal(auth.sessionKey, key); assert.equal(auth.user, identity); assert.equal(auth.isAuthenticated, true)
})
test('revoked refresh clears state; network outage retains session', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); const old = auth.token, original = handler
  handler = async config => { if (config.url.endsWith('/refresh')) fail(config, 503); return original(config) }
  await assert.rejects(refreshAccessToken(old)); assert.equal(auth.token, old); assert.equal(redirects.length, 0)
  handler = original; revoked = true
  await assert.rejects(refreshAccessToken(old)); assert.equal(auth.token, ''); assert.equal(redirects.length, 1)
})
test('manual logout calls server then revoked cookie cannot restore', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); await auth.logout({ redirect: false })
  assert.equal(revoked, true); assert.equal(auth.token, ''); assert.equal(await auth.ensureSession(), false)
  assert.equal(calls.filter(c => c.url.endsWith('/logout')).length, 1)
})
test('late old account 401 never clears or retries into new account', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); const old = auth.token
  writeToken(token(2)); await auth.fetchUserInfo(); const count = calls.length
  await assert.rejects(handleRequestError(failure(old)))
  assert.equal(auth.user.id, 2); assert.equal(calls.length, count); assert.equal(redirects.length, 0)
})
test('old epoch response cannot affect re-login even to same session key', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); const old = auth.token
  storage.set('weather:auth:epoch', 'new-login')
  await assert.rejects(handleRequestError(failure(old, { _authEpoch: '' })))
  assert.equal(auth.token, old); assert.equal(redirects.length, 0)
})
test('focus renews an expired token without clearing chat identity', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); writeToken(token(1, -1))
  events.get('focus')(); await new Promise(resolve => setImmediate(resolve))
  assert.equal(auth.isAuthenticated, true); assert.equal(redirects.length, 0); assert.equal(refreshes, 2)
})
test('cross-tab rotation preserves identity; logout clears it', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); const key = auth.sessionKey
  storage.set('token', token()); events.get('storage')({ key: 'token' })
  assert.equal(auth.sessionKey, key); assert.equal(auth.user.id, 1)
  storage.delete('token'); events.get('storage')({ key: 'token' })
  assert.equal(auth.user, null); assert.equal(redirects.length, 1)
})
test('proactive timer renews before expiry without clearing identity', async () => {
  const originalSet = global.setTimeout, originalClear = global.clearTimeout
  const timers = new Set()
  global.setTimeout = (fn, delay) => { const item = { fn, delay, unref() {} }; timers.add(item); return item }
  global.clearTimeout = item => timers.delete(item)
  try {
    const auth = useAuthStore(); await auth.ensureSession(); writeToken(token(1, 70))
    const scheduled = [...timers][0]
    assert.ok(scheduled.delay > 8000 && scheduled.delay <= 10000)
    scheduled.fn(); await new Promise(resolve => setImmediate(resolve))
    assert.equal(refreshes, 2); assert.equal(auth.user.id, 1); assert.equal(redirects.length, 0)
    disposePinia(pinia)
  } finally { global.setTimeout = originalSet; global.clearTimeout = originalClear }
})
test('late me response from old identity cannot hydrate new account', async () => {
  let finish
  const auth = useAuthStore(), original = handler
  handler = config => config.url.endsWith('/me') ? new Promise(resolve => { finish=()=>resolve(response(config,{id:1})) }) : original(config)
  const old = auth.ensureSession(); await new Promise(resolve => setImmediate(resolve))
  handler = original; writeToken(token(2)); await auth.fetchUserInfo(); finish(); await old
  assert.equal(auth.user.id, 2)
})
test('failed manual logout does not claim session revocation and can be retried', async () => {
  const auth = useAuthStore(); await auth.ensureSession(); const original = handler
  handler = config => { if(config.url.endsWith('/logout')) fail(config,503); return original(config) }
  await assert.rejects(auth.logout()); assert.equal(auth.user.id,1); assert.equal(redirects.length,0)
  handler = original; await auth.logout({redirect:false}); assert.equal(auth.token,''); assert.equal(revoked,true)
})
test('short-lived login does not hold cookie lock while me needs refresh', {timeout:1000}, async () => {
  const original=handler
  handler=config=>config.url.endsWith('/login') ? Promise.resolve(response(config,{access_token:token(1,45)})) : original(config)
  const auth=useAuthStore()
  assert.equal(await auth.handleLogin({username:'a',password:'test-password'}),true)
  assert.equal(refreshes,1);assert.equal(auth.user.id,1)
})
