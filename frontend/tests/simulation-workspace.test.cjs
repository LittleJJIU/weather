const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync } = require('esbuild')
const req = createRequire(path.resolve(__dirname, '../package.json'))
const axios = req('axios')
let local, tab, blocked, pinia, auth, workspace
const token = (id, lifetime = 3600) => 'e30.' + Buffer.from(JSON.stringify({ id, sid: `session-${id}`,
  exp: Math.floor(Date.now() / 1000) + lifetime })).toString('base64url') + '.test'
global.window = { location: { pathname: '/simulation', search: '', hash: '', replace() {} }, addEventListener() {}, removeEventListener() {} }
global.localStorage = { getItem: key => local.get(key) ?? null, setItem: (key, value) => { if(blocked && key.startsWith('weather:simulation:'))throw Error('unavailable');local.set(key, String(value)) }, removeItem: key => local.delete(key) }
global.sessionStorage = { getItem: key => { if (blocked) throw Error('unavailable'); return tab.get(key) ?? null },
  setItem: (key, value) => { if (blocked) throw Error('unavailable'); tab.set(key, String(value)) } }
axios.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {},
  data: config.url.endsWith('/logout') ? {} : { id: JSON.parse(Buffer.from(config.headers.Authorization.split('.')[1], 'base64url')).id } })
const code = buildSync({ stdin: { contents: `export { createPinia, setActivePinia, disposePinia } from 'pinia';
  export { useAuthStore } from './src/store/auth'; export { writeToken } from './src/utils/authSession';
  export { useSimulationStore } from './src/store/simulation';`, resolveDir: path.resolve(__dirname, '..'), loader: 'ts' },
  bundle: true, packages: 'external', platform: 'node', format: 'cjs', write: false }).outputFiles[0].text
const mod = { exports: {} }; new Function('require', 'module', 'exports', code)(req, mod, mod.exports)
const { createPinia, setActivePinia, disposePinia, useAuthStore, useSimulationStore, writeToken } = mod.exports
async function initialize() {
  pinia = createPinia(); setActivePinia(pinia)
  auth = useAuthStore(); await auth.fetchUserInfo(); workspace = useSimulationStore()
}
beforeEach(async () => { local = new Map([['token', token(1)]]); tab = new Map(); blocked = false; await initialize() })
afterEach(() => disposePinia(pinia))
const id = 'a'.repeat(32)
function remember() { workspace.rememberRoute({ mode: 'reconstruction', eventId: '7' }); workspace.rememberJob(7, id) }

test('top navigation restores the last mode, event and exact task identity', () => {
  remember()
  assert.deepEqual(workspace.restoreQuery({}), { mode: 'reconstruction', eventId: '7', jobId: id })
  assert.equal(workspace.jobFor(7), id)
  const saved = JSON.parse(local.get('weather:simulation:v1:user:1'))
  assert.deepEqual(saved, { version: 1, mode: 'reconstruction', eventId: 7, jobId: id })
  workspace.rememberRoute({ mode: 'generate', eventId: '7' })
  assert.equal(workspace.restoreQuery({}).mode, 'generate')
  assert.equal(workspace.restoreQuery({ mode: 'reconstruction' }).eventId, '7')
})

test('browser restart restores validated per-user persistent context after tab storage is cleared', async () => {
  remember(); tab.clear(); disposePinia(pinia); await initialize()
  assert.equal(workspace.eventId, 7); assert.equal(workspace.jobFor(7), id)
  assert.equal(workspace.restoreQuery({}).mode, 'reconstruction')
})

test('manual upload tasks restore without an event and do not inherit a previous event', async () => {
  remember()
  const manual='b'.repeat(32)
  assert.deepEqual(workspace.restoreQuery({mode:'reconstruction',jobId:manual}),{mode:'reconstruction',jobId:manual})
  workspace.rememberRoute({mode:'reconstruction',jobId:manual})
  workspace.rememberJob(null,manual)
  assert.equal(workspace.eventId,null)
  assert.deepEqual(workspace.restoreQuery({}),{mode:'reconstruction',jobId:manual})
  disposePinia(pinia);await initialize()
  assert.deepEqual(workspace.restoreQuery({}),{mode:'reconstruction',jobId:manual})
  workspace.forgetSelection(manual)
  assert.deepEqual(workspace.restoreQuery({}),{mode:'reconstruction'})
})

test('legacy tab selection migrates and explicit job links select exact older results', async () => {
  tab.set('weather:simulation:v1:user:1',JSON.stringify({version:1,mode:'reconstruction',eventId:7,jobId:id}))
  disposePinia(pinia);await initialize()
  assert.equal(workspace.jobFor(7),id)
  assert.ok(local.has('weather:simulation:v1:user:1'))
  const older='b'.repeat(32)
  workspace.rememberRoute({mode:'reconstruction',eventId:'7',jobId:older})
  assert.equal(workspace.jobFor(7),older)
  assert.equal(workspace.restoreQuery({}).jobId,older)
})

test('explicit links override previous events and cannot attach an old job to a new event', () => {
  remember()
  assert.deepEqual(workspace.restoreQuery({mode:'reconstruction',eventId:'8'}), {mode:'reconstruction',eventId:'8'})
  workspace.rememberRoute({mode:'reconstruction',eventId:'8'})
  assert.equal(workspace.jobFor(8), null); assert.equal(workspace.jobFor(7), null)
  assert.equal(workspace.restoreQuery({mode:'reconstruction',eventId:'invalid'}).eventId,'invalid')
  workspace.rememberRoute({mode:'reconstruction',eventId:'invalid'})
  assert.equal(workspace.eventId,null)
})

test('logout and account changes clear live context without exposing the previous account', async () => {
  remember(); await auth.logout({redirect:false})
  assert.equal(workspace.eventId,null); assert.equal(workspace.jobFor(7),null)
  writeToken(token(2)); await auth.fetchUserInfo()
  assert.deepEqual(workspace.restoreQuery({}),{mode:'generate'})
  workspace.rememberRoute({mode:'reconstruction',eventId:'8'})
  writeToken(token(1)); await auth.fetchUserInfo()
  assert.equal(workspace.eventId,7); assert.equal(workspace.jobFor(7),id)
})

test('same-session token rotation preserves context; blocked storage still supports in-app navigation', () => {
  remember(); writeToken(token(1,7200))
  assert.equal(workspace.jobFor(7),id)
  blocked=true
  workspace.rememberRoute({mode:'reconstruction',eventId:'8'}); workspace.rememberJob(8,id)
  assert.equal(workspace.restoreQuery({}).eventId,'8'); assert.equal(workspace.jobFor(8),id)
})

test('invalid persisted identifiers never become task URLs', async () => {
  tab.set('weather:simulation:v1:user:1',JSON.stringify({version:1,mode:'reconstruction',eventId:-1,jobId:'../../private'}))
  disposePinia(pinia); await initialize()
  assert.equal(workspace.eventId,null); assert.equal(workspace.jobId,null)
})
