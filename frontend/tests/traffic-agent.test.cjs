// Uses Node's test runner and Vite's existing esbuild; installs no test framework.
const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync, build } = require('esbuild')
const fs = require('node:fs')
const localRequire = createRequire(path.resolve(__dirname, '../package.json'))
const axios = localRequire('axios')
const { InspectionServer, TOKEN1, TOKEN2 } = require('./inspection-server-fixture.cjs')

let storage, calls, chatHandler, inspectionHandler, statusEnabled, identityFails, pinia, server, uploadHandler, reviewHandler
global.window = { location: { pathname: '/agent/traffic', search: '', hash: '', replace() {} }, matchMedia: () => ({ matches: false }) }
global.localStorage = {
  getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, String(value)),
  removeItem: key => storage.delete(key),
}

const response = (config, data) => ({ config, data, status: 200, statusText: 'OK', headers: {} })
axios.defaults.adapter = async config => {
  if (config.url.endsWith('/auth/refresh')) return response(config, { access_token: storage.get('token') })
  if (config.url.endsWith('/auth/logout')) return response(config, { status: 'ok' })
  calls.push(config)
  if (config.url === '/api/v1/auth/me') {
    if (identityFails) throw { response: { status: 503 } }
    const id = server.owner(config)
    return response(config, { id, username: `user-${id}`, role: 'admin' })
  }
  if (config.url === '/api/v1/agent/status') return response(config, {
    enabled: statusEnabled, model: 'qwen3-vl-8b-thinking', timeoutSeconds: 300,
    maxMessageChars: 4000, toolsEnabled: true, reasoningModes: ['auto', 'fast', 'deep'], status: statusEnabled ? 'configured' : 'disabled',
  })
  if (config.url === '/api/v1/agent/chat') return chatHandler(config, JSON.parse(config.data))
  if (config.url === '/api/v1/agent/attachments') return uploadHandler(config)
  if (/^\/api\/v1\/agent\/events\/[0-9]+\/review$/.test(config.url)) return reviewHandler(config)
  if (config.url.startsWith('/api/v1/agent/inspection/conversations')) return server.handle(config)
  if (config.url === '/api/v1/agent/inspection/chat') {
    const body = JSON.parse(config.data), result = await inspectionHandler(config, body)
    return response(config, server.commit(config, body, result.data))
  }
  throw new Error('Unexpected URL: ' + config.url)
}

const compiled = buildSync({
  stdin: {
    contents: `export { createPinia, setActivePinia, disposePinia } from 'pinia';
      export { useAuthStore } from './src/store/auth';
      export { pageLinks } from './src/navigation';
      export { readTrafficPreview } from './src/api/agent/chatJobs';
      export { useTrafficAgentStore } from './src/store/agent/traffic';
      export { useInspectionAgentStore } from './src/store/agent/inspection';`,
    resolveDir: path.resolve(__dirname, '..'), loader: 'ts',
  }, bundle: true, platform: 'node', format: 'cjs', packages: 'external', write: false,
}).outputFiles[0].text
const compiledModule = { exports: {} }
new Function('require', 'module', 'exports', compiled)(localRequire, compiledModule, compiledModule.exports)
const { createPinia, setActivePinia, disposePinia, useAuthStore, useTrafficAgentStore, useInspectionAgentStore } = compiledModule.exports

function successful(config, body) {
  return response(config, { conversationId: 'server-conversation', requestId: body.clientRequestId,
    message: '已完成交通分析', toolsUsed: [], model: 'qwen3-vl-8b-thinking', latencyMs: 5 })
}
const turn = () => new Promise(resolve => setImmediate(resolve))

beforeEach(() => {
  storage = new Map([['token', TOKEN1]])
  calls = []
  server = new InspectionServer()
  statusEnabled = true
  identityFails = false
  chatHandler = successful
  uploadHandler = config => response(config, { id: 'a'.repeat(32), name: decodeURIComponent(config.headers['X-Attachment-Name']),
    kind: 'video', size: 20, source: 'upload' })
  reviewHandler = config => response(config, { prompt: '请复核事件 #7，请聚焦黄色框提示的车辆，引用可见证据和时间点。',
    attachment: { id: 'event-7', name: '事件7证据.mp4', kind: 'video', size: 200, source: 'event', eventId: 7 } })
  inspectionHandler = (config, body) => response(config, { ...successful(config, body).data,
    message: '已完成巡检问答', model: 'inspection-qwen3-8b' })
  pinia = createPinia()
  setActivePinia(pinia)
})
afterEach(() => disposePinia(pinia))

test('Traffic sends only to Weather with its own timeout and bounded conversational history', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  assert.equal(store.canSend, true)
  store.setDraft('解释交通监测')
  await store.sendMessage()
  store.setDraft('继续解释')
  await store.sendMessage()
  const chats = calls.filter(c => c.url === '/api/v1/agent/chat')
  assert.equal(chats.length, 2)
  assert.equal(chats[0].timeout, 310000)
  assert.equal(chats[0].headers.Authorization, 'Bearer ' + TOKEN1)
  const second = JSON.parse(chats[1].data)
  assert.deepEqual(second.history.map(m => m.role), ['user', 'assistant'])
  assert.equal(second.conversationId, 'server-conversation')
  assert.equal(store.currentConversation.messages.length, 4)
  assert.equal(store.connected, true)
  assert.ok(calls.every(c => c.url.startsWith('/api/v1/')))
})

test('Traffic distinguishes a chat timeout from a login renewal timeout', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  queueTimeout('/api/v1/auth/refresh')
  store.setDraft('为什么摄像头1画面没有检测框')
  await store.sendMessage()
  assert.match(store.error, /登录续期请求超时/)
  queueTimeout('/api/v1/agent/chat')
  await store.retryMessage(store.currentConversation.messages.at(-1).id)
  assert.match(store.error, /Traffic 问答接口响应超时/)

  function queueTimeout(url) {
    chatHandler = async () => { throw new axios.AxiosError('timeout', 'ECONNABORTED', { url }) }
  }
})

test('Traffic navigation only links to local menu destinations and survives history reload', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  chatHandler = async (config, body) => response(config, { ...successful(config, body).data,
    message: '打开数据中心，选择设备管理。', pageLinks: ['设备管理', '设备管理', 'https://invalid.example/'] })
  store.setDraft('设备管理页面从哪里进入')
  await store.sendMessage()
  const { pageLinks } = compiledModule.exports
  assert.deepEqual(pageLinks(store.currentConversation.messages.at(-1).pageLinks),
    [{ label: '设备管理', path: '/data-center?tab=devices' }])
  await turn()
  disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  const restored = useTrafficAgentStore()
  await restored.initialize()
  assert.equal(pageLinks(restored.currentConversation.messages.at(-1).pageLinks)[0].path, '/data-center?tab=devices')
  assert.deepEqual(pageLinks(['摄像头调度', '告警记录']).map(item => item.path),
    ['/settings?tab=scheduling', '/tunnel?tab=alerts'])
  assert.deepEqual(pageLinks(['//unexpected', 'javascript:alert(1)', '__proto__', {}]), [])
})

test('Traffic displays direct diagnostic replies without marking the model connected', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  chatHandler = async (config, body) => response(config, { ...successful(config, body).data,
    message: '当前 AI 推理已关闭。', modelInvoked: false })
  store.setDraft('为什么摄像头1画面没有检测框')
  await store.sendMessage()
  assert.equal(store.currentConversation.messages.at(-1).content, '当前 AI 推理已关闭。')
  assert.equal(store.connected, false)
})

test('upstream failure keeps login and manual retry reuses the same request id', async () => {
  chatHandler = async () => { throw { response: { status: 502, data: { detail: { code: 'upstream_auth_error', message: '模型授权失败' } } } } }
  const store = useTrafficAgentStore()
  await store.initialize()
  store.setDraft('测试失败')
  await store.sendMessage()
  assert.equal(store.currentConversation.messages.length, 1)
  const failed = store.currentConversation.messages[0]
  assert.equal(failed.status, 'error')
  assert.equal(localStorage.getItem('token'), TOKEN1)
  assert.equal(calls.filter(c => c.url.endsWith('/chat')).length, 1)
  chatHandler = successful
  await store.retryMessage(failed.id)
  const chats = calls.filter(c => c.url.endsWith('/chat'))
  assert.equal(JSON.parse(chats[0].data).clientRequestId, JSON.parse(chats[1].data).clientRequestId)
  assert.equal(store.currentConversation.messages.length, 2)
})

test('deleting an in-flight conversation does not recreate it when a reply arrives', async () => {
  let finish
  chatHandler = (config, body) => new Promise(resolve => { finish = () => resolve(successful(config, body)) })
  const store = useTrafficAgentStore()
  await store.initialize()
  store.setDraft('删除此会话')
  const pending = store.sendMessage()
  await turn()
  assert.equal(store.busy, true)
  store.deleteConversation(store.currentId)
  finish()
  await pending
  assert.equal(store.conversations.length, 0)
  assert.equal(store.busy, false)
})

test('switching login during a request cannot persist a reply into the next user account', async () => {
  let finish
  chatHandler = (config, body) => new Promise(resolve => { finish = () => resolve(successful(config, body)) })
  const store = useTrafficAgentStore()
  await store.initialize()
  store.setDraft('用户一的私有问题')
  const pending = store.sendMessage()
  await turn()
  const auth = useAuthStore()
  localStorage.setItem('token', TOKEN2)
  auth.token = TOKEN2
  assert.equal(store.userId, null) // Stale auth.user is not a verified identity.
  await store.initialize()
  assert.equal(store.userId, '2')
  finish()
  await pending
  assert.equal(store.conversations.length, 0)
  assert.equal(store.busy, false)
  assert.ok(!String(localStorage.getItem('weather:agent:v1:user:2:traffic')).includes('用户一'))
})

test('pending messages restored after reload become retryable failures', async () => {
  const id = 'saved-conversation'
  localStorage.setItem('weather:agent:v1:user:1:traffic', JSON.stringify({ version: 1, currentId: id, drafts: {}, conversations: [{
    id, workspace: 'traffic', title: '历史', createdAt: 1, updatedAt: 1,
    messages: [{ id: 'saved-message', role: 'user', content: '未完成的问题', createdAt: 1, status: 'pending', clientRequestId: 'saved-request' }],
  }] }))
  const store = useTrafficAgentStore()
  await store.initialize()
  assert.equal(store.currentConversation.messages[0].status, 'error')
  await store.retryMessage('saved-message')
  assert.equal(JSON.parse(calls.find(c => c.url.endsWith('/chat')).data).clientRequestId, 'saved-request')
})

test('Inspection creates a server conversation without calling the model', async () => {
  const store = useInspectionAgentStore()
  await store.initialize()
  store.setDraft('巡检问题')
  await store.newConversation()
  assert.equal(store.currentConversation.messages.length, 0)
  assert.ok(server.rows.has(store.currentId))
  assert.equal(calls.filter(c => c.url.endsWith('/chat')).length, 0)
})

test('Inspection sends through its own adapter, blocks duplicate sends and retains history', async () => {
  const store = useInspectionAgentStore()
  await store.initialize()
  let finish
  const successfulInspection = inspectionHandler
  inspectionHandler = (config, body) => new Promise(resolve => {
    finish = () => resolve(successfulInspection(config, body))
  })
  store.setDraft('北桥需要巡检')
  const pending = store.sendMessage()
  await turn()
  assert.equal(store.pending, true)
  assert.equal(store.modelStatus, 'pending')
  store.setDraft('继续分析')
  await store.sendMessage()
  assert.equal(calls.filter(c => c.url.endsWith('/inspection/chat')).length, 1)
  finish()
  await pending
  assert.equal(store.pending, false)
  assert.equal(store.modelStatus, 'connected')
  inspectionHandler = successfulInspection
  await store.sendMessage()
  const chats = calls.filter(c => c.url.endsWith('/inspection/chat'))
  assert.equal(chats.length, 2)
  assert.equal(chats[0].timeout, 120000)
  const body = JSON.parse(chats[1].data)
  assert.equal(body.conversationId, store.currentId)
  assert.equal(body.history, undefined)
  assert.equal(store.currentConversation.messages.length, 4)
  assert.ok(!calls.some(c => c.url === '/api/v1/agent/status' || c.url === '/api/v1/agent/chat'))
})

test('Inspection failures remain retryable with the same request id', async () => {
  const successfulInspection = inspectionHandler
  inspectionHandler = async () => { throw { response: { status: 503,
    data: { detail: { message: '巡检模型暂不可用' } } } } }
  const store = useInspectionAgentStore()
  await store.initialize()
  store.setDraft('重试巡检问题')
  await store.sendMessage()
  const message = store.currentConversation.messages[0]
  // A 503 without a committed request ID has an unknown outcome. Recover
  // the same turn without reflecting untrusted upstream text in the UI.
  assert.equal(message.status, 'unknown')
  assert.equal(message.error, '服务暂时不可用，请稍后重试。')
  assert.equal(store.retryMessageId, message.id)
  assert.equal(store.canSend, false)
  inspectionHandler = successfulInspection
  await store.retryMessage(message.id)
  const chats = calls.filter(c => c.url.endsWith('/inspection/chat'))
  assert.equal(JSON.parse(chats[0].data).clientRequestId, JSON.parse(chats[1].data).clientRequestId)
  assert.equal(store.currentConversation.messages.length, 2)
  assert.equal(store.requestError, '')
  assert.equal(store.retryMessageId, undefined)
})

test('Inspection discards late replies after the login identity changes', async () => {
  let finish
  const successfulInspection = inspectionHandler
  inspectionHandler = (config, body) => new Promise(resolve => {
    finish = () => resolve(successfulInspection(config, body))
  })
  const store = useInspectionAgentStore()
  await store.initialize()
  store.setDraft('用户一的巡检资料')
  const pending = store.sendMessage()
  await turn()
  localStorage.setItem('token', TOKEN2)
  useAuthStore().token = TOKEN2
  assert.equal(store.userId, null)
  await store.initialize()
  assert.equal(store.userId, '2')
  finish()
  await pending
  assert.equal(store.conversations.length, 0)
  assert.equal(store.pending, false)
  assert.ok(!String(localStorage.getItem('weather:agent:v1:user:2:inspection')).includes('用户一'))
})

test('disabled models and unverified identities cannot send even with a cached auth.user', async () => {
  statusEnabled = false
  const store = useTrafficAgentStore()
  await store.initialize()
  store.setDraft('不应发送')
  await store.sendMessage()
  assert.equal(store.canSend, false)
  assert.equal(store.conversations.length, 0)
  identityFails = true
  useAuthStore().token = 'unverified-token'
  await store.initialize()
  assert.equal(store.userId, null)
  assert.equal(store.canSend, false)
})

test('history excludes local/failed/system messages and preserves pairs when trimmed', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  store.setDraft('do-not-send-local')
  store.sendLocalMessage()
  const messages = store.currentConversation.messages
  messages.push({ id: 'system-message', role: 'system', content: 'do-not-send-system', createdAt: 1, status: 'completed' })
  for (let i = 0; i < 8; i += 1) {
    messages.push({ id: `user-${i}`, role: 'user', content: 'u'.repeat(4000), createdAt: 1, status: 'completed' })
    messages.push({ id: `assistant-${i}`, role: 'assistant', content: 'a'.repeat(4000), createdAt: 1, status: 'completed' })
  }
  messages.push({ id: 'failed-message', role: 'user', content: 'do-not-send-failed', createdAt: 1, status: 'error' })
  store.setDraft('当前请求')
  await store.sendMessage()
  const body = JSON.parse(calls.find(c => c.url.endsWith('/chat')).data)
  assert.ok(body.history.length <= 12)
  assert.ok(body.history.reduce((sum, item) => sum + item.content.length, 0) <= 16000)
  assert.equal(body.history[0].role, 'user')
  assert.ok(!JSON.stringify(body).includes('do-not-send'))
})

test('partial final replies stay visible and preserve the incomplete-answer warning after reload', async () => {
  const warning = '回答达到输出上限，以上内容可能不完整。'
  chatHandler = (config, body) => response(config, { ...successful(config, body).data,
    message: '已查询到的部分交通信息', truncated: true, warning })
  const store = useTrafficAgentStore()
  await store.initialize()
  store.setDraft('查看当前交通状况')
  await store.sendMessage()
  assert.equal(store.currentConversation.messages[1].content, '已查询到的部分交通信息')
  assert.equal(store.currentConversation.messages[1].warning, warning)
  assert.equal(store.currentConversation.messages[1].status, 'completed')
  disposePinia(pinia)
  pinia = createPinia()
  setActivePinia(pinia)
  const restored = useTrafficAgentStore()
  await restored.initialize()
  assert.equal(restored.currentConversation.messages[1].warning, warning)
  assert.equal(calls.filter(c => c.url.endsWith('/chat')).length, 1)
})

test('event review prepares a separate editable draft and sends no model request until explicit send', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  store.setDraft('之前未发送的新对话')
  assert.equal(await store.prepareReview('7'), true)
  assert.equal(store.currentConversation.messages.length, 0)
  assert.equal(store.draftAttachments[0].id, 'event-7')
  assert.match(store.draft, /复核事件/)
  assert.match(store.draft, /请聚焦黄色框/)
  assert.equal(calls.filter(c => c.url.endsWith('/chat')).length, 0)
  store.setDraft('我修改后的复核问题')
  await store.sendMessage()
  const body = JSON.parse(calls.find(c => c.url === '/api/v1/agent/chat').data)
  assert.equal(body.message, '我修改后的复核问题')
  assert.ok(!body.message.includes('T1'), 'Editing the visible question must not silently restore target instructions')
  assert.deepEqual(body.attachmentIds, ['event-7'])
  assert.equal(calls.find(c => c.url === '/api/v1/agent/chat').timeout, 610000)
  assert.ok(!JSON.stringify(body).includes('video_path'))
  assert.equal(store.currentConversation.messages[0].attachments[0].id, 'event-7')
  store.newConversation()
  assert.equal(store.draft, '之前未发送的新对话')
  assert.equal(store.draftAttachments.length, 0)
})

test('upload uses authenticated binary body, keeps filename out of URL, and waits for user send', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  const { File } = require('node:buffer')
  await store.uploadFiles([new File(['synthetic'], '交通证据.mp4', { type: 'video/mp4' })])
  const upload = calls.find(c => c.url === '/api/v1/agent/attachments')
  assert.ok(upload)
  assert.equal(upload.headers.Authorization, 'Bearer ' + TOKEN1)
  assert.equal(upload.headers['X-Attachment-Name'], encodeURIComponent('交通证据.mp4'))
  assert.equal(upload.params, undefined)
  assert.equal(store.draftAttachments[0].name, '交通证据.mp4')
  assert.equal(calls.filter(c => c.url.endsWith('/chat')).length, 0)
  assert.match(store.draft, /分析附件/)
  await store.sendMessage()
  assert.deepEqual(JSON.parse(calls.find(c => c.url.endsWith('/chat')).data).attachmentIds, ['a'.repeat(32)])
  assert.ok(!String(localStorage.getItem('weather:agent:v1:user:1:traffic')).includes('synthetic'))
})

test('attachment ownership switches discard late uploads and cannot contaminate the next login', async () => {
  let finish
  uploadHandler = config => new Promise(resolve => { finish = () => resolve(response(config,
    { id: 'a'.repeat(32), name: 'private.mp4', kind: 'video', size: 10, source: 'upload' })) })
  const store = useTrafficAgentStore()
  await store.initialize()
  const { File } = require('node:buffer')
  const uploading = store.uploadFiles([new File(['synthetic'], 'private.mp4')])
  await turn()
  assert.equal(store.preparing, true)
  assert.equal(store.canSend, false)
  localStorage.setItem('token', TOKEN2)
  useAuthStore().token = TOKEN2
  await store.initialize()
  finish()
  await uploading
  assert.equal(store.draftAttachments.length, 0)
  assert.equal(store.preparing, false)
  assert.ok(!String(localStorage.getItem('weather:agent:v1:user:2:traffic')).includes('private'))
})

test('failed review retries the original attachments and restores evidence and drafts after reload', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  await store.prepareReview('7')
  chatHandler = async () => { throw { response: { status: 503, data: { detail: { message: '模型暂不可用' } } } } }
  await store.sendMessage()
  const failed = store.currentConversation.messages[0]
  store.removeAttachment('event-7')
  chatHandler = (config, body) => response(config, { ...successful(config, body).data, evidence: [{
    id: 'event-7', name: '事件7证据.mp4', kind: 'video', size: 200, source: 'event', eventId: 7,
    durationSeconds: 10, frames: [{ index: 1, timestampSeconds: 0 }, { index: 2, timestampSeconds: 1.25 }], note: '抽取2帧',
  }], warning: '回答包含未提供的证据帧编号，请以实际清单为准。' })
  await store.retryMessage(failed.id)
  const chats = calls.filter(c => c.url === '/api/v1/agent/chat').map(c => JSON.parse(c.data))
  assert.deepEqual(chats[0].attachmentIds, chats[1].attachmentIds)
  assert.equal(chats[0].clientRequestId, chats[1].clientRequestId)
  store.setAttachments([failed.attachments[0]])
  store.setDraft('请进一步说明')
  disposePinia(pinia)
  pinia = createPinia(); setActivePinia(pinia)
  const restored = useTrafficAgentStore()
  await restored.initialize()
  assert.equal(restored.currentConversation.messages[1].evidence[0].frames[1].timestampSeconds, 1.25)
  assert.match(restored.currentConversation.messages[1].warning, /未提供的证据帧/)
  assert.equal(restored.draftAttachments[0].id, 'event-7')
  assert.equal(restored.draft, '请进一步说明')
})

test('too many or oversize files never start an upload or model request', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  await store.uploadFiles(Array.from({ length: 4 }, () => ({ name: 'sample.mp4', size: 1 })))
  assert.match(store.error, /最多 3/)
  await store.uploadFiles([{ name: 'large.mp4', size: 201 * 1024 * 1024 }])
  assert.match(store.error, /200 MB/)
  assert.equal(calls.filter(c => c.url === '/api/v1/agent/attachments' || c.url.endsWith('/chat')).length, 0)
})

let vueComponentsPromise
function vueComponents() {
  return vueComponentsPromise ??= (async () => {
    const { parse, compileScript } = localRequire('@vue/compiler-sfc')
    const result = await build({
      stdin: { contents: `export { default as Workbench } from './src/components/agent/shared/AgentWorkbench.vue'; export { default as Composer } from './src/components/agent/shared/AgentComposer.vue'; export { default as InspectionPage } from './src/components/agent/inspection/InspectionAgent.vue'; export { default as TrafficPage } from './src/components/agent/traffic/TrafficAgent.vue'`,
        resolveDir: path.resolve(__dirname, '..'), loader: 'ts' },
      bundle: true, platform: 'node', format: 'cjs', packages: 'external', write: false,
      loader: { '.css': 'empty' },
      plugins: [{ name: 'vue-component-test', setup(builder) {
        builder.onLoad({ filter: /\.vue$/ }, args => {
          const { descriptor } = parse(fs.readFileSync(args.path, 'utf8'), { filename: args.path })
          const script = compileScript(descriptor, { id: args.path, inlineTemplate: true })
          return { contents: script.content, loader: 'ts', resolveDir: path.dirname(args.path) }
        })
      } }],
    })
    const module = { exports: {} }
    // Dialog event handlers are outside this render test; avoid loading a DOM
    // implementation just for Element Plus's browser-dependent message box.
    const renderRequire = id => id === 'element-plus' ? { ElMessageBox: {} } : localRequire(id)
    new Function('require', 'module', 'exports', result.outputFiles[0].text)(renderRequire, module, module.exports)
    return module.exports
  })()
}

async function renderAgent(component, props = {}) {
  const { createSSRApp } = localRequire('vue')
  const { renderToString } = localRequire('vue/server-renderer')
  const { createRouter, createMemoryHistory } = localRequire('vue-router')
  const app = createSSRApp(component, props)
  app.use(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/agent/inspection', component: { render: () => null } },
    { path: '/agent/traffic', component: { render: () => null } },
  ] })
  app.use(router)
  await router.push('/agent/inspection')
  return renderToString(app)
}

function assertSingleComposer(html) {
  assert.equal((html.match(/class="composer-area"/g) || []).length, 1)
  assert.equal((html.match(/<textarea\b/g) || []).length, 1)
}

const workbenchProps = () => ({ config: { workspace: 'inspection', label: 'Inspection', title: '巡检', description: '', suggestions: [] },
  conversations: [], conversation: null, currentId: null, draft: '测试消息', ready: true, storageNotice: '',
  remote: true, sending: false, placeholder: '页面提供的输入提示' })

test('notice acknowledgement button is opt-in and absent when the notice is hidden', async () => {
  const { Workbench } = await vueComponents()
  const props = { ...workbenchProps(), storageNotice: '旧记录未上传' }
  const visible = await renderAgent(Workbench, { ...props, storageNoticeDismissible: true })
  assert.ok(visible.includes('不再提醒'), visible)
  assert.ok(!(await renderAgent(Workbench, props)).includes('不再提醒'))
  assert.ok(!(await renderAgent(Workbench, { ...props, storageNotice: '', storageNoticeDismissible: true })).includes('不再提醒'))
})

test('shared workbench uses explicit remote mode and a single composer regardless of model status', async () => {
  const { Workbench } = await vueComponents()
  for (const modelStatus of [undefined, 'not-connected', 'configured', 'connected', 'error']) {
    const remote = await renderAgent(Workbench, { ...workbenchProps(), modelStatus })
    assertSingleComposer(remote)
    assert.ok(remote.includes('maxlength="4000"'))
    assert.ok(remote.includes('页面提供的输入提示'))
    assert.ok(!remote.match(/<textarea[^>]*disabled/))
    const local = await renderAgent(Workbench, { ...workbenchProps(), remote: false, modelStatus })
    assert.ok(local.includes('maxlength="20000"'))
    assert.ok(local.includes('发送消息（仅本地保存）'))
  }
  const pending = await renderAgent(Workbench, { ...workbenchProps(), sending: true, error: '巡检请求失败' })
  assertSingleComposer(pending)
  assert.ok(pending.match(/<button[^>]*class="send-button"[^>]*disabled/))
  assert.ok(pending.includes('等待中'))
  assert.ok(pending.includes('巡检请求失败'))
  assert.ok(!pending.match(/<textarea[^>]*disabled/)) // Draft editing remains available when permitted.
  const disabled = await renderAgent(Workbench, { ...workbenchProps(), sendEnabled: false })
  assert.ok(disabled.match(/<textarea[^>]*disabled/))
})

test('Traffic renders attachments and timestamp evidence while Inspection upload stays disabled', async () => {
  const { Workbench } = await vueComponents()
  const attachment = { id: 'event-7', name: '<事件>.mp4', kind: 'video', source: 'event', size: 200 }
  const props = { ...workbenchProps(), attachmentsEnabled: true, attachments: [attachment],
    config: { ...workbenchProps().config, workspace: 'traffic' },
    conversation: { id: 'review', title: '复核', messages: [
      { id: 'question', role: 'user', content: '复核', createdAt: 1, attachments: [attachment] },
      { id: 'answer', role: 'assistant', content: '证据不足', createdAt: 2, evidence: [{ ...attachment,
        frames: [{ index: 1, timestampSeconds: 1.25 }], note: '抽帧复核，结合原录像核对。' }] },
    ] } }
  const html = await renderAgent(Workbench, props)
  assert.ok(html.includes('type="file"'))
  assert.ok(html.includes('帧01 · 1.250s'))
  assert.ok(html.includes('&lt;事件&gt;.mp4'))
  assert.ok(!html.includes('<事件>'))
  assert.ok(!html.match(/class="attachment-entry"[^>]*disabled/))
  const inspection = await renderAgent(Workbench, workbenchProps())
  assert.ok(!inspection.includes('type="file"'))
  assert.ok(inspection.match(/class="attachment-entry"[^>]*disabled/))
})

test('dense evidence survives reload and renders a limited initial list of timestamps', async () => {
  const store = useTrafficAgentStore()
  await store.initialize()
  await store.prepareReview('7')
  chatHandler = (config, body) => response(config, { ...successful(config, body).data,
    evidence: [{ id: 'event-7', name: 'event.mp4', kind: 'video', size: 200, source: 'event', eventId: 7,
      frames: Array.from({ length: 150 }, (_, index) => ({ index: index + 1, timestampSeconds: index / 15, sourceFrameIndex: index * 2 })),
      sampleStride: 2, analyzedFrameCount: 150, ruleSource: 'event_snapshot', ruleSnapshotId: 'a'.repeat(64), note: '步长2采样' }] })
  await store.sendMessage()
  disposePinia(pinia)
  pinia = createPinia(); setActivePinia(pinia)
  const restored = useTrafficAgentStore()
  await restored.initialize()
  const evidence = restored.currentConversation.messages[1].evidence[0]
  assert.equal(evidence.frames.length, 150)
  assert.equal(evidence.frames[149].sourceFrameIndex, 298)
  assert.equal(evidence.analyzedFrameCount, 150)
  assert.equal(evidence.ruleSource, 'event_snapshot')
  const { Workbench } = await vueComponents()
  const html = await renderAgent(Workbench, { ...workbenchProps(), conversation: restored.currentConversation })
  assert.ok(html.includes('展开全部 150 个采样点'))
  assert.ok(html.includes('事发时快照'))
  assert.ok(!html.includes('帧150'))
})

test('both workspaces share the same guarded message retry and error UI', async () => {
  const { Workbench } = await vueComponents()
  const conversation = { id: 'failed-conversation', title: '失败消息', messages: [
    { id: 'old-failure', role: 'user', content: '早期问题', status: 'error', createdAt: 1 },
    { id: 'latest-failure', role: 'user', content: '最新问题', status: 'error', createdAt: 2 },
  ] }
  for (const workspace of ['inspection', 'traffic']) {
    for (const extra of [{}, { sending: true }, { sendEnabled: false }, { ready: false }]) {
      const props = { ...workbenchProps(), config: { ...workbenchProps().config, workspace },
        conversation, error: '服务请求失败', refreshEnabled: workspace === 'traffic', ...extra }
      const html = await renderAgent(Workbench, props)
      assertSingleComposer(html)
      assert.ok(html.includes('服务请求失败'))
      const allowed = !extra.sending && extra.sendEnabled !== false && extra.ready !== false
      assert.equal((html.match(/class="retry-button"/g) || []).length, allowed ? 1 : 0)
      assert.equal(html.includes('重新检查服务'), workspace === 'traffic')
    }
  }
  const html = await renderAgent(Workbench, { ...workbenchProps(), conversation: { ...conversation, messages: [
    { id: 'partial', role: 'assistant', content: '部分交通信息', createdAt: 1,
      status: 'completed', warning: '回答可能不完整 <script>test</script>' },
  ] } })
  assert.ok(html.includes('回答可能不完整'))
  assert.ok(!html.includes('<script>test</script>'))
})

test('Inspection pending and Traffic busy are mapped by the actual pages without sharing requests or drafts', async () => {
  const { InspectionPage, TrafficPage } = await vueComponents()
  const inspection = useInspectionAgentStore()
  const traffic = useTrafficAgentStore()
  await inspection.initialize()
  await traffic.initialize()
  inspection.setDraft('巡检独立草稿')
  traffic.setDraft('交通独立草稿')
  for (const [component, placeholder] of [[InspectionPage, '巡检辅助智能体'], [TrafficPage, '输入交通问题']]) {
    const html = await renderAgent(component)
    assertSingleComposer(html)
    assert.ok(html.includes(placeholder))
    assert.ok(!html.match(/<textarea[^>]*disabled/))
  }
  let finishInspection
  const successfulInspection = inspectionHandler
  inspectionHandler = (config, body) => new Promise(resolve => {
    finishInspection = () => resolve(successfulInspection(config, body))
  })
  const inspectionRequest = inspection.sendMessage()
  await turn()
  inspection.setDraft('巡检发送中保留的草稿')
  const inspectionBusy = await renderAgent(InspectionPage)
  const trafficIdle = await renderAgent(TrafficPage)
  assertSingleComposer(inspectionBusy)
  assert.ok(inspectionBusy.match(/<button[^>]*class="send-button"[^>]*disabled/))
  assert.ok(inspectionBusy.includes('巡检发送中保留的草稿'))
  assert.ok(!trafficIdle.match(/<button[^>]*class="send-button"[^>]*disabled/))
  assert.ok(trafficIdle.includes('交通独立草稿'))
  finishInspection()
  await inspectionRequest
  let finishTraffic
  chatHandler = (config, body) => new Promise(resolve => { finishTraffic = () => resolve(successful(config, body)) })
  const trafficRequest = traffic.sendMessage()
  await turn()
  assert.ok((await renderAgent(TrafficPage)).match(/<button[^>]*class="send-button"[^>]*disabled/))
  assert.ok(!(await renderAgent(InspectionPage)).match(/<button[^>]*class="send-button"[^>]*disabled/))
  finishTraffic()
  await trafficRequest
  assert.equal(calls.filter(c => c.url === '/api/v1/agent/chat').length, 1)
  assert.equal(calls.filter(c => c.url === '/api/v1/agent/inspection/chat').length, 1)
})

test('both actual pages disable sends for an unverified login and display their own request failures', async () => {
  const { InspectionPage, TrafficPage } = await vueComponents()
  const inspection = useInspectionAgentStore()
  const traffic = useTrafficAgentStore()
  identityFails = true
  await inspection.initialize()
  await traffic.initialize()
  for (const component of [InspectionPage, TrafficPage]) {
    const html = await renderAgent(component)
    assertSingleComposer(html)
    assert.ok(html.match(/<textarea[^>]*disabled/))
  }
  identityFails = false
  await inspection.initialize()
  await traffic.initialize()
  inspectionHandler = async () => { throw { response: { status: 503, data: { detail: { message: '巡检专属错误' } } } } }
  chatHandler = async () => { throw { response: { status: 502, data: { detail: { message: '交通专属错误' } } } } }
  for (const [store, component, message, refresh] of [[inspection, InspectionPage, '暂未获取到回答', false],
    [traffic, TrafficPage, '交通专属错误', true]]) {
    store.setDraft('失败请求')
    await store.sendMessage()
    const html = await renderAgent(component)
    assertSingleComposer(html)
    assert.ok(html.includes(message))
    if (store === inspection) {
      assert.ok(!html.includes('巡检专属错误'))
      assert.ok(html.includes('恢复结果'))
    }
    assert.equal((html.match(/class="retry-button"/g) || []).length, 1)
    assert.equal(html.includes('重新检查服务'), refresh)
  }
})

test('both workspaces restore separate drafts when switching conversations', async () => {
  for (const store of [useInspectionAgentStore(), useTrafficAgentStore()]) {
    await store.initialize()
    store.setDraft('建立第一段会话')
    await store.sendMessage()
    const first = store.currentId
    store.setDraft('第一段未发送的草稿')
    await store.newConversation()
    store.setDraft('建立第二段会话')
    await store.sendMessage()
    const second = store.currentId
    store.setDraft('第二段未发送的草稿')
    await store.selectConversation(first)
    assert.equal(store.draft, '第一段未发送的草稿')
    await store.selectConversation(second)
    assert.equal(store.draft, '第二段未发送的草稿')
  }
})

test('Composer guards submit and Enter while sending, unready, empty or composing', async () => {
  const { Composer } = await vueComponents()
  const { createRenderer, h, reactive, nextTick } = localRequire('vue')
  const node = tag => ({ tag, children: [], parent: null, props: {}, style: {}, scrollHeight: 48, focus() {} })
  const remove = child => {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = null
  }
  const renderer = createRenderer({
    createElement: node, createText: text => ({ ...node('#text'), text }), createComment: text => ({ ...node('#comment'), text }),
    setText: (element, text) => { element.text = text },
    setElementText: (element, text) => { element.text = text; element.children = [] },
    patchProp: (element, key, _previous, value) => { element.props[key] = value },
    insert: (child, parent, anchor) => {
      remove(child)
      const index = anchor ? parent.children.indexOf(anchor) : parent.children.length
      parent.children.splice(index, 0, child)
      child.parent = parent
    }, remove, parentNode: child => child.parent,
    nextSibling: child => child.parent?.children[child.parent.children.indexOf(child) + 1] ?? null,
  })
  let sends = 0
  const updates = []
  const props = reactive({ modelValue: '准备发送', ready: true, remote: true, sending: false,
    placeholder: '页面传入提示', onSend: () => { sends += 1 },
    'onUpdate:modelValue': value => { updates.push(value); props.modelValue = value } })
  const root = node('root')
  const app = renderer.createApp({ render: () => h(Composer, props) })
  app.mount(root)
  const find = (tag, current = root) => current.tag === tag ? current : current.children.map(child => find(tag, child)).find(Boolean)
  const enter = extra => find('textarea').props.onKeydown({ key: 'Enter', keyCode: 13, shiftKey: false,
    isComposing: false, preventDefault() {}, ...extra })
  const submit = () => find('form').props.onSubmit({ preventDefault() {} })
  try {
    await nextTick()
    assert.equal(find('textarea').props.placeholder, '页面传入提示')
    enter({ shiftKey: true })
    enter({ isComposing: true })
    enter({ keyCode: 229 })
    assert.equal(sends, 0)
    enter()
    assert.equal(sends, 1)
    for (const state of [{ sending: true, ready: true, modelValue: '发送中' },
      { sending: false, ready: false, modelValue: '未就绪' },
      { sending: false, ready: true, modelValue: '   ' }]) {
      Object.assign(props, state)
      await nextTick()
      submit()
      enter()
      assert.equal(sends, 1)
    }
    Object.assign(props, { ready: true, sending: false })
    find('textarea').props.onInput({ target: { value: '新的草稿' } })
    await nextTick()
    assert.equal(updates.at(-1), '新的草稿')
    assert.equal(find('textarea').props.value, '新的草稿')
    submit()
    assert.equal(sends, 2)
  } finally { app.unmount() }
})

test('Traffic preview decodes fragmented UTF-8 events and stops at the terminal marker', async () => {
  const bytes = new TextEncoder().encode(': keepalive\n\ndata: {"steps":["model"],"text":"车流"}\n\ndata: {"done":true}\\n\\n')
  const readable = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    },
  })
  const events = []
  await compiledModule.exports.readTrafficPreview(readable, new AbortController().signal, event => events.push(event))
  assert.deepEqual(events, [{ steps: ['model'], text: '车流' }])
})

test('Traffic modes reach the API and live text is scoped to the active conversation', async () => {
  const { TrafficPage } = await vueComponents()
  const store = useTrafficAgentStore()
  await store.initialize()
  assert.ok((await renderAgent(TrafficPage)).includes('推理模式'))
  store.reasoningMode = 'deep'
  let finish
  chatHandler = (config, body) => new Promise(resolve => {
    assert.equal(body.reasoningMode, 'deep')
    finish = () => resolve(successful(config, body))
  })
  store.setDraft('比较交通样本')
  const sending = store.sendMessage()
  await turn()
  store.live = { conversationId: store.currentId, steps: ['preparing', 'deep'], text: '<script>预览</script>' }
  const html = await renderAgent(TrafficPage)
  assert.ok(html.includes('深度分析'))
  assert.ok(html.includes('&lt;script&gt;预览'))
  store.live = { ...store.live, conversationId: 'different' }
  assert.ok(!(await renderAgent(TrafficPage)).includes('预览&lt;'))
  finish()
  await sending
  assert.equal(store.live, null)
})
