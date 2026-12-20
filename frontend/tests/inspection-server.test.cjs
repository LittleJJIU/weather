const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { readFileSync } = require('node:fs')
const { buildSync } = require('esbuild')
const { createRequire } = require('node:module')
const req = createRequire(path.resolve(__dirname, '../package.json'))
const axios = req('axios')
const { InspectionServer, root, response, TOKEN1, TOKEN2 } = require('./inspection-server-fixture.cjs')
let storage, server, calls, handler, pinia
global.window = { location: { pathname: '/agent/inspection', search: '', hash: '', replace() {} } }
global.localStorage = { getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, String(value)), removeItem: key => storage.delete(key) }
axios.defaults.adapter = async config => {
  if (config.url.endsWith('/auth/refresh')) return response(config, { access_token: storage.get('token') })
  if (config.url.endsWith('/auth/logout')) return response(config, { status: 'ok' })
  calls.push(config)
  if (config.url.endsWith('/auth/me')) return response(config, { id: server.owner(config), role: 'user' })
  if (config.url.startsWith(root)) return server.handle(config)
  if (config.url.endsWith('/inspection/chat')) return handler(config, JSON.parse(config.data))
  throw new Error(config.url)
}
const code = buildSync({ stdin: { contents: `export { createPinia,setActivePinia,disposePinia } from 'pinia';
  export { useAuthStore } from './src/store/auth'; export { useInspectionAgentStore } from './src/store/agent/inspection';`,
  resolveDir: path.resolve(__dirname, '..'), loader: 'ts' }, bundle: true, packages: 'external', platform: 'node', format: 'cjs', write: false }).outputFiles[0].text
const mod = { exports: {} }; new Function('require', 'module', 'exports', code)(req, mod, mod.exports)

test('chat message UI does not render RAG source metadata', () => {
  const component = readFileSync(path.resolve(__dirname, '../src/components/agent/shared/AgentMessage.vue'), 'utf8')
  assert.doesNotMatch(component, /参考来源|knowledge-sources|message\.sources/)
  assert.doesNotMatch(component, /v-html/)
  assert.match(component, /inlineMarkdown/)
  assert.match(component, /markdown-ordered/)
  assert.match(component, /正在处理…/)
  assert.match(component, /暂未获取到回答/)
  assert.doesNotMatch(component, /请求 ID|错误码|Agent 调用失败/)
})
const { createPinia, setActivePinia, disposePinia, useAuthStore, useInspectionAgentStore } = mod.exports
function commit(config, body) { return response(config, server.commit(config, body,
  { message: '服务器回答', model: 'mock', requestId: body.clientRequestId, conversationId: body.conversationId })) }
beforeEach(() => {
  storage = new Map([['token', TOKEN1]]); server = new InspectionServer(); calls = []; handler = commit
  pinia = createPinia(); setActivePinia(pinia)
})
afterEach(() => disposePinia(pinia))
const turn = () => new Promise(resolve => setImmediate(resolve))

test('server list pagination, rename, delete and canonical message reload', async () => {
  for (let i = 0; i < 23; i++) server.create(1, '会话' + i)
  server.create(2, '用户二私密')
  const store = useInspectionAgentStore(); await store.initialize()
  assert.equal(store.conversations.length, 20); assert.equal(store.hasMoreConversations, true)
  await store.loadMoreConversations(); assert.equal(store.conversations.length, 23)
  await store.newConversation(); const id = store.currentId
  await store.renameConversation(id, '新名字'); assert.equal(store.currentConversation.title, '新名字')
  store.setDraft('消息'); await store.sendMessage()
  assert.equal(store.currentConversation.messages[0].id.startsWith('sql-'), true)
  assert.deepEqual(Object.keys(JSON.parse(calls.find(item => item.url.endsWith('/inspection/chat')).data)).sort(),
    ['clientRequestId', 'conversationId', 'message'])
  await store.deleteConversation(id); assert.equal(server.rows.has(id), false)
  assert.equal(store.conversations.some(item => item.id === id), false)
})

test('older pages keep complete chronological history without duplicates', async () => {
  const row = server.create(1), store = useInspectionAgentStore()
  for (let i = 0; i < 61; i++) server.commit({ headers: { Authorization: 'Bearer ' + TOKEN1 } },
    { conversationId: row.id, clientRequestId: 'seed-' + i, message: '问题' + i }, { message: '答' })
  await store.initialize(); assert.equal(store.currentConversation.messages.length, 50)
  await store.loadOlderMessages(); await store.loadOlderMessages()
  assert.equal(store.currentConversation.messages.length, 122)
  assert.equal(store.hasMoreMessages, false)
  assert.deepEqual(store.currentConversation.messages.map(item => item.metadata.sequence), Array.from({ length: 122 }, (_, i) => i + 1))
})

test('reload restores selection and draft but never hydrates local chat history', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); store.setDraft('问题'); await store.sendMessage()
  const id = store.currentId; store.setDraft('未发送草稿')
  const raw = storage.get('weather:inspection:ui:v2:user:1')
  assert.equal(raw.includes('服务器回答'), false)
  disposePinia(pinia); pinia = createPinia(); setActivePinia(pinia)
  const restored = useInspectionAgentStore(); await restored.initialize()
  assert.equal(restored.currentId, id); assert.equal(restored.draft, '未发送草稿')
  assert.equal(restored.currentConversation.messages.length, 2)
})

test('knowledge sources survive SQL reload and conversation switching', async () => {
  const source = { document_id: 'doc-1', chunk_id: 'chunk-1',
    title: '已验证测试文档', section: '连接说明' }
  const store = useInspectionAgentStore(); await store.initialize(); await store.newConversation('知识会话')
  const id = store.currentId
  handler = (config, body) => response(config, server.commit(config, body,
    { message: '依据知识库回答。', model: 'mock', requestId: body.clientRequestId,
      conversationId: body.conversationId, sources: [source] }))
  store.setDraft('Go1连接方式'); await store.sendMessage()
  assert.deepEqual(store.currentConversation.messages[1].sources, [source])
  await store.newConversation('空会话'); assert.equal(store.currentConversation.messages.length, 0)
  await store.selectConversation(id)
  assert.deepEqual(store.currentConversation.messages[1].sources, [source])
  disposePinia(pinia); pinia = createPinia(); setActivePinia(pinia)
  const restored = useInspectionAgentStore(); await restored.initialize()
  assert.equal(restored.currentId, id)
  assert.deepEqual(restored.currentConversation.messages[1].sources, [source])
})

test('legacy records stay untouched; nonexistent selection is not revived', async () => {
  const legacy = JSON.stringify({ conversations: [{ id: 'old', messages: [{ content: '旧私有聊天' }] }] })
  storage.set('weather:agent:v1:user:1:inspection', legacy)
  storage.set('weather:inspection:ui:v2:user:1', JSON.stringify({ version: 2, currentId: 'old', drafts: {} }))
  const store = useInspectionAgentStore(); await store.initialize()
  assert.equal(store.currentId, null); assert.equal(store.conversations.length, 0)
  assert.ok(store.storageNotice.includes('未上传'))
  assert.equal(storage.get('weather:agent:v1:user:1:inspection'), legacy)
  assert.equal(calls.some(item => item.method === 'post'), false)
})

test('acknowledging legacy notice survives reload without uploading or changing old records', async () => {
  const legacyKey = 'weather:agent:v1:user:1:inspection', legacy = '{"messages":["旧记录"]}'
  storage.set(legacyKey, legacy)
  const store = useInspectionAgentStore(); await store.initialize()
  assert.equal(store.storageNoticeDismissible, true)
  store.setDraft('保留草稿'); store.dismissStorageNotice()
  assert.equal(store.storageNotice, '')
  assert.equal(store.storageNoticeDismissible, false)
  store.setDraft('更新草稿')
  disposePinia(pinia); pinia = createPinia(); setActivePinia(pinia)
  const restored = useInspectionAgentStore(); await restored.initialize()
  assert.equal(restored.storageNotice, '')
  assert.equal(restored.draft, '更新草稿')
  assert.equal(storage.get(legacyKey), legacy)
  assert.equal(calls.some(item => item.method === 'post'), false)
})

test('legacy acknowledgement is isolated per verified user and survives switching accounts', async () => {
  for (const id of [1, 2]) storage.set(`weather:agent:v1:user:${id}:inspection`, '{"messages":[]}')
  const store = useInspectionAgentStore(); await store.initialize(); store.dismissStorageNotice()
  storage.set('token', TOKEN2); useAuthStore().token = TOKEN2; await store.initialize()
  assert.equal(store.userId, '2')
  assert.equal(store.storageNoticeDismissible, true)
  assert.ok(store.storageNotice.includes('未上传'))
  storage.set('token', TOKEN1); useAuthStore().token = TOKEN1; await store.initialize()
  assert.equal(store.userId, '1')
  assert.equal(store.storageNotice, '')
})

test('failed acknowledgement persistence keeps a visible non-dismissible storage warning', async () => {
  storage.set('weather:agent:v1:user:1:inspection', '{"messages":[]}')
  const store = useInspectionAgentStore(); await store.initialize()
  const setItem = localStorage.setItem
  try {
    localStorage.setItem = () => { throw new Error('Storage unavailable') }
    store.dismissStorageNotice()
    assert.ok(store.storageNotice.includes('保存失败'))
    assert.equal(store.storageNoticeDismissible, false)
    const warning = store.storageNotice; store.dismissStorageNotice()
    assert.equal(store.storageNotice, warning)
  } finally { localStorage.setItem = setItem }
})

test('lost response reconciles SQL result without executing another request', async () => {
  handler = (config, body) => { commit(config, body); throw { code: 'ECONNABORTED' } }
  const store = useInspectionAgentStore(); await store.initialize(); store.setDraft('超时问题'); await store.sendMessage()
  assert.equal(calls.filter(item => item.url.endsWith('/inspection/chat')).length, 1)
  assert.equal(store.currentConversation.messages.length, 2)
  assert.equal(store.retryMessageId, undefined)
})

test('unknown retry keeps request ID; processing blocks new sends; durable failure explicitly gets new ID', async () => {
  handler = () => { throw { response: { status: 409, data: { detail: { code: 'request_processing', message: '处理中' } } } } }
  const store = useInspectionAgentStore(); await store.initialize(); store.setDraft('首次'); await store.sendMessage()
  const first = store.currentConversation.messages.at(-1).clientRequestId
  assert.equal(store.currentConversation.messages.at(-1).status, 'unknown')
  store.setDraft('不能并发'); await store.sendMessage()
  assert.equal(calls.filter(item => item.url.endsWith('/inspection/chat')).length, 1)
  handler = (config, body) => { throw { response: { status: 503, data: { detail: { requestId: body.clientRequestId, code: 'model_unavailable', message: '模型未启动', retryable: true } } } } }
  await store.retryMessage(store.retryMessageId)
  assert.equal(store.currentConversation.messages.at(-1).clientRequestId, first)
  assert.equal(store.currentConversation.messages.at(-1).status, 'failed')
  handler = commit; await store.retryMessage(store.retryMessageId)
  const last = JSON.parse(calls.filter(item => item.url.endsWith('/inspection/chat')).at(-1).data)
  assert.notEqual(last.clientRequestId, first); assert.equal(store.currentConversation.messages.length, 2)
})

test('old account and old conversation responses never enter the new selection', async () => {
  let finish
  handler = (config, body) => new Promise(resolve => { finish = () => resolve(commit(config, body)) })
  const store = useInspectionAgentStore(); await store.initialize(); store.setDraft('账号一私密')
  const pending = store.sendMessage(); await turn()
  storage.set('token', TOKEN2); useAuthStore().token = TOKEN2
  assert.equal(store.currentConversation, null)
  await store.initialize(); finish(); await pending
  assert.equal(store.conversations.length, 0)
  assert.equal(JSON.stringify([...storage.entries()].filter(([key]) => key.endsWith(':2'))).includes('账号一私密'), false)
})

for (const [name, detail] of [
  ['validation', () => []],
  ['model_request_rejected', body => ({ requestId: body.clientRequestId,
    code: 'model_request_rejected', retryable: true, message: '请缩短消息后重试。' })]
]) {
  test(`${name} 422 restores editable text, survives reload and sends a corrected request with a fresh ID`, async () => {
    handler = (_config, body) => { throw { response: { status: 422, data: { detail: detail(body) } } } }
    const store = useInspectionAgentStore(); await store.initialize()
    store.setDraft('需要修改'); await store.sendMessage()
    const failed = store.currentConversation.messages.at(-1)
    assert.equal(failed.status, 'failed')
    assert.equal(store.canSend, true)
    assert.equal(store.draft, '需要修改')
    store.setDraft('修正问题')
    disposePinia(pinia); pinia = createPinia(); setActivePinia(pinia)
    const restored = useInspectionAgentStore(); await restored.initialize()
    assert.equal(restored.draft, '修正问题')
    assert.equal(restored.canSend, true)
    assert.equal(restored.retryMessageId, undefined)
    handler = commit; await restored.sendMessage()
    const requests = calls.filter(item => item.url.endsWith('/inspection/chat'))
    assert.equal(requests.length, 2)
    const last = JSON.parse(requests.at(-1).data)
    assert.equal(last.message, '修正问题')
    assert.notEqual(last.clientRequestId, failed.clientRequestId)
    assert.equal(restored.currentConversation.messages.length, 2)
  })
}

test('422 and 503 have distinct failed versus recoverable UI state', async () => {
  for (const [status, state] of [[422, 'failed'], [503, 'unknown']]) {
    const store = useInspectionAgentStore(); await store.initialize(); await store.newConversation()
    handler = () => { throw { response: { status, data: { detail: [] } } } }
    store.setDraft('问题'); await store.sendMessage()
    assert.equal(store.currentConversation.messages.at(-1).status, state)
    assert.equal(Boolean(store.retryMessageId), status === 503)
    assert.equal(store.requestError, '')
    assert.ok(store.currentConversation.messages.at(-1).error)
  }
})

test('completed historical response does not restore internal degradation warning', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); await store.newConversation()
  handler = (config, body) => response(config, server.commit(config, body, {
    message: '告警查询已完成。', model: 'mock', status: 'degraded', completion_status: 'completed',
    user_message: 'Embedding fallback internal detail', requestId: body.clientRequestId,
    conversationId: body.conversationId,
  }))
  store.setDraft('查询告警'); await store.sendMessage()
  const assistant = store.currentConversation.messages.at(-1)
  assert.equal(assistant.metadata.completionStatus, 'completed')
  assert.equal(assistant.warning, undefined)
  assert.equal(store.requestError, '')
})

test('error mapping never forwards unconstrained backend detail text', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); await store.newConversation()
  handler = () => { throw { response: { status: 500, data: { detail: {
    code: 'private_database_error', message: 'SQL stack private-secret', user_message: 'Agent breaker private-secret',
  } } } } }
  store.setDraft('问题'); await store.sendMessage()
  const text = store.currentConversation.messages.at(-1).error
  assert.equal(text, '服务暂时不可用，请稍后重试。')
  assert.doesNotMatch(text, /SQL|Agent|private-secret/)
  assert.equal(store.requestError, '')
})

function titleClock(t) {
  const timers = new Map(); let serial = 0
  const originalSet = global.setTimeout, originalClear = global.clearTimeout
  t.mock.method(global, 'setTimeout', (fn, delay, ...args) => {
    if (![1000, 2000, 3000, 5000, 8000, 12000].includes(delay)) return originalSet(fn, delay, ...args)
    const id = 'title-' + ++serial; timers.set(id, { fn, delay }); return id
  })
  t.mock.method(global, 'clearTimeout', id => { if (!timers.delete(id)) originalClear(id) })
  return {
    get size() { return timers.size },
    async next() {
      const [id, timer] = timers.entries().next().value
      timers.delete(id); await timer.fn(); await turn()
    },
  }
}

test('first question creates temporary title and poll updates title without replacing messages or draft', async t => {
  const clock = titleClock(t), store = useInspectionAgentStore(); await store.initialize()
  store.setDraft('请统计最近三天桥梁危险裂缝并分析告警变化趋势'.repeat(20)); await store.sendMessage()
  const id = store.currentId, row = server.rows.get(id), messages = store.currentConversation.messages
  assert.equal(row.title, '新会话')
  assert.equal(JSON.parse(calls.find(item => item.url === root && item.method === 'post').data).title, '新会话')
  assert.equal(clock.size, 1)
  store.setDraft('下一轮草稿'); row.title = '桥梁危险裂缝趋势'
  await clock.next()
  assert.equal(store.currentConversation.title, row.title)
  assert.equal(store.currentConversation.messages, messages)
  assert.equal(store.draft, '下一轮草稿'); assert.equal(clock.size, 0)
})

test('title refresh is bounded when model result is unavailable', async t => {
  const clock = titleClock(t), store = useInspectionAgentStore(); await store.initialize()
  store.setDraft('你好'); await store.sendMessage()
  const before = calls.length
  for (let i = 0; i < 6; i++) { assert.equal(clock.size, 1); await clock.next() }
  assert.equal(calls.length - before, 6); assert.equal(clock.size, 0)
  assert.equal(store.currentConversation.title, '新会话'); assert.equal(store.requestError, '')
})

test('failed first turn starts no poll; successful explicit retry starts title refresh', async t => {
  const clock = titleClock(t), store = useInspectionAgentStore(); await store.initialize()
  handler = (config, body) => { throw { response: { status: 503, data: { detail: {
    requestId: body.clientRequestId, code: 'model_unavailable', message: '模型未启动', retryable: true } } } } }
  store.setDraft('你好'); await store.sendMessage(); assert.equal(clock.size, 0)
  handler = commit; await store.retryMessage(store.retryMessageId); assert.equal(clock.size, 1)
  server.rows.get(store.currentId).title = '巡检问候'; await clock.next()
  assert.equal(store.currentConversation.title, '巡检问候')
})

test('selection changes, deletion, manual rename and logout cancel title refresh', async t => {
  const clock = titleClock(t), store = useInspectionAgentStore(); await store.initialize()
  async function pendingTitle() {
    await store.newConversation(); store.setDraft('告警查询'); await store.sendMessage()
    assert.equal(clock.size, 1); return store.currentId
  }
  const first = await pendingTitle(); await store.newConversation(); assert.equal(clock.size, 0)
  await store.selectConversation(first); assert.equal(clock.size, 1)
  await store.renameConversation(first, '用户指定标题'); assert.equal(clock.size, 0)
  const deleted = await pendingTitle(); await store.deleteConversation(deleted); assert.equal(clock.size, 0)
  await pendingTitle()
  storage.delete('token'); useAuthStore().token = ''; assert.equal(clock.size, 0)
  assert.equal(store.currentConversation, null)
})

test('in-flight title response cannot overwrite a manual rename or enter another account', async t => {
  const clock = titleClock(t), store = useInspectionAgentStore(); await store.initialize()
  store.setDraft('告警统计'); await store.sendMessage()
  let finish
  const handle = server.handle.bind(server)
  server.handle = config => {
    if (config.method === 'get' && config.url === root + '/' + store.currentId && !finish) {
      const stale = handle(config)
      finish = () => stale
      return new Promise(resolve => { const result = finish; finish = () => resolve(result()) })
    }
    return handle(config)
  }
  const polling = clock.next(); await turn()
  await store.renameConversation(store.currentId, '我的标题'); finish(); await polling
  assert.equal(store.currentConversation.title, '我的标题'); assert.equal(clock.size, 0)
  server.handle = handle
  await store.newConversation(); store.setDraft('用户一问题'); await store.sendMessage()
  storage.set('token', TOKEN2); useAuthStore().token = TOKEN2; await store.initialize()
  assert.equal(clock.size, 0); assert.equal(store.userId, '2'); assert.equal(store.conversations.length, 0)
})

test('relogin reloads SQL title and resumes bounded refresh for a still pending title', async t => {
  const clock = titleClock(t), store = useInspectionAgentStore(); await store.initialize()
  store.setDraft('查询告警'); await store.sendMessage(); const id = store.currentId
  storage.delete('token'); useAuthStore().token = ''; assert.equal(clock.size, 0)
  storage.set('token', TOKEN1); useAuthStore().token = TOKEN1; await store.initialize()
  assert.equal(store.currentId, id); assert.equal(clock.size, 1)
  server.rows.get(id).title = '巡检告警概览'; await clock.next()
  assert.equal(store.currentConversation.title, '巡检告警概览')
  storage.delete('token'); useAuthStore().token = ''
  storage.set('token', TOKEN1); useAuthStore().token = TOKEN1; await store.initialize()
  assert.equal(store.currentConversation.title, '巡检告警概览'); assert.equal(clock.size, 0)
})


test('history excludes empty conversations including pending or failed first turns', async () => {
  server.create(1, '旧的空会话')
  const store = useInspectionAgentStore(); await store.initialize()
  assert.equal(store.historyConversations.length, 0)
  await store.newConversation()
  const id = store.currentId
  assert.equal(store.currentConversation.id, id)
  assert.equal(store.historyConversations.length, 0)
  let finish
  handler = (config, body) => new Promise(resolve => { finish = () => resolve(commit(config, body)) })
  store.setDraft('第一条问题')
  const sending = store.sendMessage(); await turn()
  assert.equal(store.currentConversation.messages.length, 1)
  assert.equal(store.historyConversations.length, 0)
  finish(); await sending
  assert.deepEqual(store.historyConversations.map(item => item.id), [id])
  assert.equal(store.historyConversations[0].messageCount, 2)
  await store.newConversation()
  handler = (config, body) => { throw { response: { status: 503, data: { detail: {
    requestId: body.clientRequestId, code: 'model_unavailable', message: '模型未启动', retryable: true } } } } }
  store.setDraft('失败的首条问题'); await store.sendMessage()
  assert.equal(store.currentConversation.messageCount, 0)
  assert.deepEqual(store.historyConversations.map(item => item.id), [id])
  await store.refresh()
  assert.deepEqual(store.historyConversations.map(item => item.id), [id])
  handler = commit; await store.retryMessage(store.retryMessageId)
  assert.equal(store.historyConversations.length, 2)
})
