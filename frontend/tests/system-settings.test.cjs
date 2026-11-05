const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync } = require('esbuild')
const { parse, compileScript } = require('@vue/compiler-sfc')
const localRequire = createRequire(path.resolve(__dirname, '../package.json'))
const axios = localRequire('axios')
const { createRenderer, nextTick } = localRequire('vue')
const { TOKEN1, response } = require('./inspection-server-fixture.cjs')

let storage, calls, redirects, notifications, app, state, failure
global.window = { location: { pathname: '/settings', search: '', hash: '', hostname: 'localhost', port: '5173',
  replace: value => redirects.push(value) } }
global.location = window.location
global.document = { documentElement: { style: { setProperty() {} } } }
global.localStorage = { getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, String(value)), removeItem: key => storage.delete(key) }
const profile = { visible_classes: ['car'], analytics_classes: ['car'], inference_classes: ['car'],
  class_thresholds: { car: .25 }, class_colors: {}, show_labels: true, show_confidence: true, show_track_id: false }
const policy = () => ({ automatic: true, total_fps_limit: null, min_fps: 2, target_fps: 4,
  weight: 1, max_frame_age_seconds: 2, cameras: {} })
axios.defaults.adapter = async config => {
  calls.push(config)
  if (config.url === '/api/v1/auth/refresh') throw { config, response: { status: 401 } }
  if (config.url.startsWith('/api/v1/settings/scheduling') && failure) {
    const status = config.url.endsWith('/status') ? failure.status : failure.config
    if (status) throw { config, response: { status, data: { detail: 'test error' } } }
  }
  if (config.url === '/api/v1/settings/scheduling/status') return response(config, { active_cameras: 2, cameras: [], effective_total_fps: 8 })
  if (config.url === '/api/v1/settings/scheduling') return response(config, config.method === 'put' ? JSON.parse(config.data) : policy())
  if (config.url === '/api/v1/settings/anomaly') return response(config, { enabled: true, trigger_cooldown: 600 })
  if (config.url === '/api/v1/settings/detection') return response(config, {
    catalog: [], default_profile: profile, global_profile: profile, device_overrides: {} })
  if (config.url === '/api/v1/devices/') return response(config, [{ id: 'A', name: 'Camera A' }])
  if (config.url === '/api/v1/health') return response(config, { status: 'ok', inference_url: 'http://test-inference' })
  if (config.url === '/api/v1/auth/me') return response(config, { id: 1, username: 'test-admin', role: 'admin' })
  throw new Error('Unexpected request: ' + config.url)
}

const filename = path.resolve(__dirname, '../src/components/SystemSettings.vue')
const { descriptor } = parse(fs.readFileSync(filename, 'utf8'), { filename })
const script = compileScript(descriptor, { id: 'settings-regression' })
const code = buildSync({ stdin: { contents: script.content, resolveDir: path.dirname(filename), loader: 'ts' },
  bundle: true, platform: 'node', packages: 'external', format: 'cjs', write: false }).outputFiles[0].text
const moduleResult = { exports: {} }
const requireForComponent = name => name === 'element-plus' ? {
  ElMessage: Object.fromEntries(['error', 'success', 'warning', 'info'].map(key => [key, value => notifications.push(value)]))
} : localRequire(name)
new Function('require', 'module', 'exports', code)(requireForComponent, moduleResult, moduleResult.exports)
const component = moduleResult.exports.default
component.render = () => null
const renderer = createRenderer({ createComment: () => ({}), insert() {}, remove() {}, parentNode() {}, nextSibling() {} })
const settle = async () => { await nextTick(); await new Promise(resolve => setImmediate(resolve)); await nextTick() }
beforeEach(async () => {
  storage = new Map([['token', TOKEN1]]); calls = []; redirects = []; notifications = []; failure = null
  app = renderer.createApp(component)
  app.mount({})
  state = app._instance.setupState
  await settle()
})
afterEach(() => app.unmount())

test('settings load and save use authenticated client and unwrap response data once', async () => {
  state.currentTab = 'scheduling'; await settle()
  assert.equal(state.schedulingLoaded, true)
  assert.equal(state.schedulerStatus.active_cameras, 2)
  assert.equal(state.scheduling.target_fps, 4)
  assert.equal(state.accountInfo.username, 'test-admin')
  assert.equal(state.netStatus.inferenceUrl, 'http://test-inference')
  assert.equal(await state.saveScheduling(), true)
  assert.equal(await state.saveAnomalyConfig(), true)
  assert.equal(await state.saveDetectionConfig(), true)
  assert.ok(calls.filter(call => call.method === 'put').length >= 3)
  assert.ok(calls.every(call => call.headers.Authorization === 'Bearer ' + TOKEN1))
  assert.equal(redirects.length, 0)
})

test('403 explains administrator access and stops polling without logging out', async () => {
  failure = { config: 403, status: 403 }
  state.currentTab = 'scheduling'; await settle()
  assert.match(state.schedulingError, /管理员/)
  assert.equal(state.schedulingLoaded, false)
  assert.equal(state.schedulerStatus, null)
  assert.equal(state.schedulingTimer, undefined)
  assert.equal(storage.get('token'), TOKEN1)
  assert.equal(redirects.length, 0)
})

test('401 with revoked refresh expires the sent identity and does not continue status polling', async () => {
  failure = { config: 401, status: 401 }
  state.currentTab = 'scheduling'; await settle()
  assert.match(state.schedulingError, /登录/)
  assert.equal(state.schedulingTimer, undefined)
  assert.equal(storage.has('token'), false)
  assert.equal(redirects.length, 1)
})

test('successful status refresh cannot hide a configuration load failure', async () => {
  failure = { config: 503, status: 0 }
  state.currentTab = 'scheduling'; await settle()
  assert.match(state.schedulingError, /配置/)
  assert.equal(state.schedulingLoaded, false)
  await state.refreshSchedulingStatus()
  assert.match(state.schedulingError, /配置/)
})

test('source-following detection policy saves without an artificial per-camera FPS cap', async () => {
  state.currentTab = 'scheduling'; await settle()
  state.schedulingSourceRate = true
  state.schedulingDeviceId = 'A'
  state.schedulingOverrideEnabled = true
  assert.equal(state.schedulingCameraSourceRate, true)
  assert.equal(await state.saveScheduling(), true)
  const body = JSON.parse(calls.findLast(call => call.method === 'put' && call.url.endsWith('/scheduling')).data)
  assert.equal(body.policy_version, 2)
  assert.equal(body.target_fps, undefined)
  assert.equal(body.cameras.A.target_fps, undefined)
  assert.equal(body.total_fps_limit, null)
})
