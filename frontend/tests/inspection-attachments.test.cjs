const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync } = require('esbuild')
const req = createRequire(path.resolve(__dirname, '../package.json'))
const axios = req('axios')
const { InspectionServer, root, response, fail, TOKEN1 } = require('./inspection-server-fixture.cjs')
let storage, server, files, sent, pinia, sequence, failUpload, loseChat
global.window = { location: { pathname: '/agent/inspection', search: '', hash: '', replace() {} } }
global.localStorage = { getItem: key => storage.get(key) ?? null,
  setItem: (key, value) => storage.set(key, String(value)), removeItem: key => storage.delete(key) }
const attachmentRoot = '/api/v1/agent/inspection/attachments'
axios.defaults.adapter = async config => {
  if (config.url.endsWith('/auth/refresh')) return response(config, { access_token: storage.get('token') })
  if (config.url.endsWith('/auth/me')) return response(config, { id: 1, role: 'user' })
  if (config.url.startsWith(root)) return server.handle(config)
  if (config.url.startsWith(attachmentRoot)) {
    if (config.url === attachmentRoot && config.method === 'post') {
      if (failUpload) { failUpload = false; return fail(config, 503, 'attachment_busy', '上传失败') }
      const id = (++sequence).toString(16).padStart(32, '0')
      const item = { id, name: decodeURIComponent(config.headers['X-File-Name']), kind: 'text', size: 12,
        source: 'upload', mime: 'text/plain', metadata: {}, available: true,
        conversationId: config.params.conversationId, linked: false }
      files.set(id, item); return response(config, item)
    }
    if (config.url === attachmentRoot) return response(config, { items: [...files.values()].filter(
      item => item.conversationId === config.params.conversationId && !item.linked) })
    const id = config.url.slice(attachmentRoot.length + 1).split('/')[0]
    if (!files.has(id)) return fail(config, 404, 'not_found', '不可访问')
    if (config.method === 'delete') { files.delete(id); return response(config, undefined) }
    return response(config, { attachment: files.get(id), chunks: [{ index: 0, text: '服务器附件内容' }] })
  }
  if (config.url.endsWith('/inspection/chat')) {
    const body = JSON.parse(config.data); sent.push(body)
    if (loseChat) { loseChat = false; throw new Error('connection lost') }
    const result = server.commit(config, body, { message: '服务器回答', model: 'mock',
      requestId: body.clientRequestId, conversationId: body.conversationId })
    const row = server.rows.get(body.conversationId)
    const user = row.messages.find(item => item.clientRequestId === body.clientRequestId && item.role === 'user')
    user.attachments = (body.attachmentIds || []).map(id => { files.get(id).linked = true; return files.get(id) })
    return response(config, result)
  }
  throw new Error(config.url)
}
const code = buildSync({ stdin: { contents: `export {createPinia,setActivePinia,disposePinia} from 'pinia';
  export {useInspectionAgentStore} from './src/store/agent/inspection';`, resolveDir: path.resolve(__dirname, '..'), loader: 'ts' },
  bundle: true, packages: 'external', platform: 'node', format: 'cjs', write: false }).outputFiles[0].text
const mod = { exports: {} }; new Function('require', 'module', 'exports', code)(req, mod, mod.exports)
const { createPinia, setActivePinia, disposePinia, useInspectionAgentStore } = mod.exports
beforeEach(() => {
  storage = new Map([['token', TOKEN1]]); server = new InspectionServer(); files = new Map(); sent = []
  sequence = 0; failUpload = false; loseChat = false
  pinia = createPinia(); setActivePinia(pinia)
})
afterEach(() => disposePinia(pinia))
const file = () => new File(['测试内容'], 'notes.md', { type: 'text/plain' })

test('uploads use shared composer state and SQL drafts survive reload without local file metadata', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); await store.uploadAttachments([file()])
  assert.equal(store.attachments.length, 1)
  const id = store.attachments[0].id, cid = store.currentId
  const raw = storage.get('weather:inspection:ui:v2:user:1')
  assert.equal(raw.includes('notes.md'), false)
  disposePinia(pinia); pinia = createPinia(); setActivePinia(pinia)
  const restored = useInspectionAgentStore(); await restored.initialize()
  assert.equal(restored.currentId, cid); assert.equal(restored.attachments[0].id, id)
})

test('delete waits for server and removes only that draft attachment', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); await store.uploadAttachments([file(), file()])
  const id = store.attachments[0].id; await store.removeAttachment(id)
  assert.equal(files.has(id), false); assert.equal(store.attachments.length, 1)
})

test('failed upload can be retried without duplicating successful attachments', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); failUpload = true
  await store.uploadAttachments([file()]); assert.equal(store.failedUploads.length, 1)
  await store.retryUploads(); assert.equal(store.failedUploads.length, 0); assert.equal(store.attachments.length, 1)
})

test('attachment IDs participate in send and remain stable during automatic unknown-result retry', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); await store.uploadAttachments([file()])
  const id = store.attachments[0].id; store.setDraft('分析附件'); loseChat = true
  await store.sendMessage()
  assert.equal(sent.length, 2)
  assert.equal(sent[0].clientRequestId, sent[1].clientRequestId)
  assert.deepEqual(sent[0].attachmentIds, [id]); assert.deepEqual(sent[1].attachmentIds, [id])
  assert.equal(store.currentConversation.messages[0].attachments[0].id, id)
  await store.refresh(); assert.equal(store.currentConversation.messages[0].attachments[0].id, id)
  assert.equal(store.attachments.length, 0)
})

test('conversation switch isolates unsent attachment drafts and rejects over-three selection', async () => {
  const store = useInspectionAgentStore(); await store.initialize(); await store.uploadAttachments([file()])
  const original = store.currentId; await store.newConversation(); assert.equal(store.attachments.length, 0)
  await store.selectConversation(original); assert.equal(store.attachments.length, 1)
  await store.uploadAttachments([file(), file(), file()]); assert.equal(store.attachments.length, 1)
  assert.match(store.attachmentFailure, /最多3/)
})
