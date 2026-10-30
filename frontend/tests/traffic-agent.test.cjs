// Uses Node's test runner and Vite's existing esbuild; installs no test framework.
const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync, build } = require('esbuild')
const fs = require('node:fs')
const localRequire = createRequire(path.resolve(__dirname, '../package.json'))
const axios = localRequire('axios')

let storage, calls, chatHandler, inspectionHandler, statusEnabled, identityFails, pinia
global.window = { location: { pathname: '/agent/traffic', search: '', hash: '', replace() {} }, matchMedia: () => ({ matches: false }) }
global.localStorage = {
  getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, String(value)),
  removeItem: key => storage.delete(key),
}

const response = (config, data) => ({ config, data, status: 200, statusText: 'OK', headers: {} })
axios.defaults.adapter = async config => {
  calls.push(config)
  if (config.url === '/api/v1/auth/me') {
    if (identityFails) throw { response: { status: 503 } }
    const id = config.headers.Authorization === 'Bearer token-2' ? 2 : 1
    return response(config, { id, username: `user-${id}`, role: 'admin' })
  }
  if (config.url === '/api/v1/agent/status') return response(config, {
    enabled: statusEnabled, model: 'qwen3-vl-8b-thinking', timeoutSeconds: 300,
    maxMessageChars: 4000, toolsEnabled: true, status: statusEnabled ? 'configured' : 'disabled',
  })
  if (config.url === '/api/v1/agent/chat') return chatHandler(config, JSON.parse(config.data))
  if (config.url === '/api/v1/agent/inspection/chat') return inspectionHandler(config, JSON.parse(config.data))
  throw new Error('Unexpected URL: ' + config.url)
}

const compiled = buildSync({
  stdin: {
    contents: `export { createPinia, setActivePinia, disposePinia } from 'pinia';
      export { useAuthStore } from './src/store/auth';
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
  storage = new Map([['token', 'token-1']])
  calls = []
  statusEnabled = true
  identityFails = false
  chatHandler = successful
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
  assert.equal(chats[0].headers.Authorization, 'Bearer token-1')
  const second = JSON.parse(chats[1].data)
  assert.deepEqual(second.history.map(m => m.role), ['user', 'assistant'])
  assert.equal(second.conversationId, 'server-conversation')
  assert.equal(store.currentConversation.messages.length, 4)
  assert.equal(store.connected, true)
  assert.ok(calls.every(c => c.url.startsWith('/api/v1/')))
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
  assert.equal(localStorage.getItem('token'), 'token-1')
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
  localStorage.setItem('token', 'token-2')
  auth.token = 'token-2'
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

test('Inspection preserves local-only sending without a model/status request', async () => {
  const store = useInspectionAgentStore()
  await store.initialize()
  store.setDraft('巡检问题')
  store.sendLocalMessage()
  assert.equal(store.currentConversation.messages[0].status, 'local')
  assert.equal(calls.filter(c => c.url.startsWith('/api/v1/agent/')).length, 0)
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
  assert.equal(body.conversationId, 'server-conversation')
  assert.deepEqual(body.history.map(item => item.role), ['user', 'assistant'])
  assert.equal(body.history[0].content, '北桥需要巡检')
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
  assert.equal(store.requestError, '巡检模型暂不可用')
  assert.equal(store.retryMessageId, message.id)
  assert.equal(store.modelStatus, 'error')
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
  localStorage.setItem('token', 'token-2')
  useAuthStore().token = 'token-2'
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

test('shared workbench renders Inspection input enabled by default and Traffic disabled while busy', async () => {
  const { parse, compileScript } = localRequire('@vue/compiler-sfc')
  const result = await build({
    stdin: { contents: `export { default as Workbench } from './src/components/agent/shared/AgentWorkbench.vue'`,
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
  const { createSSRApp } = localRequire('vue')
  const { renderToString } = localRequire('vue/server-renderer')
  const { createRouter, createMemoryHistory } = localRequire('vue-router')
  const props = { config: { workspace: 'inspection', label: 'Inspection', title: '巡检', description: '', suggestions: [] },
    conversations: [], conversation: null, currentId: null, draft: '测试消息', ready: true, storageNotice: '' }
  async function renderWorkbench(extra = {}) {
    const app = createSSRApp(module.exports.Workbench, { ...props, ...extra })
    const router = createRouter({ history: createMemoryHistory(), routes: [
      { path: '/agent/inspection', component: { render: () => null } },
      { path: '/agent/traffic', component: { render: () => null } },
    ] })
    app.use(router)
    await router.push('/agent/inspection')
    return renderToString(app)
  }
  const inspection = await renderWorkbench()
  assert.ok(!inspection.match(/<textarea[^>]*disabled/))
  assert.ok(inspection.includes('仅本地保存'))
  const inspectionConnected = await renderWorkbench({ modelStatus: 'configured' })
  assert.ok(inspectionConnected.includes('巡检辅助智能体'))
  assert.ok(!inspectionConnected.includes('composer-caption'))
  assert.ok(!inspectionConnected.match(/<textarea[^>]*disabled/))
  const inspectionPending = await renderWorkbench({ modelStatus: 'pending', pending: true,
    requestError: '巡检请求失败', retryMessageId: 'failed-inspection-message' })
  assert.ok(inspectionPending.match(/<button[^>]*class="send-button"[^>]*disabled/))
  assert.ok(inspectionPending.includes('等待中'))
  assert.ok(inspectionPending.includes('重试最后一条消息'))
  const traffic = await renderWorkbench({ config: { ...props.config, workspace: 'traffic', label: 'Traffic' },
    remote: true, sendEnabled: false, sending: true, modelStatus: 'qwen3-vl · 已配置' })
  assert.ok(traffic.match(/<textarea[^>]*disabled/))
  assert.ok(traffic.includes('等待中'))
  assert.ok(traffic.includes('输入交通问题'))
  assert.ok(!traffic.includes('巡检辅助智能体'))
  const partial = await renderWorkbench({ remote: true, conversation: { id: 'partial-conversation', title: '部分回答',
    messages: [{ id: 'partial-reply', role: 'assistant', type: 'text', content: '部分交通信息', createdAt: 1,
      status: 'completed', warning: '回答可能不完整 <script>test</script>' }] } })
  assert.ok(partial.includes('回答可能不完整'))
  assert.ok(!partial.includes('<script>test</script>'))
})
