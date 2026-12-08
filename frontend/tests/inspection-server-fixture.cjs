const root = '/api/v1/agent/inspection/conversations'
const response = (config, data) => ({ config, data, status: 200, statusText: 'OK', headers: {} })
const fail = (config, status, code) => { throw { config, response: { status, data: { detail: { code, message: code } } } } }
const testToken = (id, expires = Math.floor(Date.now() / 1000) + 3600) =>
  Buffer.from('{"alg":"HS256"}').toString('base64url') + '.' +
  Buffer.from(JSON.stringify({ id, username: 'test-' + id, exp: expires })).toString('base64url') + '.test-signature'
const TOKEN1 = testToken(1), TOKEN2 = testToken(2)
class InspectionServer {
  constructor() { this.rows = new Map(); this.serial = 0; this.sequence = 0 }
  owner(config) {
    try { return JSON.parse(Buffer.from(String(config.headers.Authorization).split('.')[1], 'base64url')).id }
    catch { return 1 }
  }
  create(owner, title = '服务器会话') {
    const id = 'server-' + ++this.serial, now = new Date(1700000000000 + this.serial * 1000).toISOString()
    const row = { id, title, owner, createdAt: now, updatedAt: now, messageCount: 0, messages: [], receipts: new Map() }
    this.rows.set(id, row); return row
  }
  summary(row) { const { id, title, createdAt, updatedAt, messageCount } = row; return { id, title, createdAt, updatedAt, messageCount } }
  owned(config, id) {
    const row = this.rows.get(id)
    if (!row || row.owner !== this.owner(config)) fail(config, 404, 'conversation_not_found')
    return row
  }
  handle(config) {
    const method = config.method, id = config.url.slice(root.length + 1), body = config.data ? JSON.parse(config.data) : {}
    if (config.url === root) {
      if (method === 'post') return response(config, this.summary(this.create(this.owner(config), body.title)))
      const all = [...this.rows.values()].filter(row => row.owner === this.owner(config)).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
      const { offset = 0, limit = 20 } = config.params || {}
      return response(config, { items: all.slice(offset, offset + limit).map(row => this.summary(row)),
        total: all.length, hasMore: offset + limit < all.length, limit, offset })
    }
    const row = this.owned(config, id)
    if (method === 'delete') { this.rows.delete(id); return response(config, undefined) }
    if (method === 'patch') { row.title = body.title; return response(config, this.summary(row)) }
    const { limit = 50, beforeSequence } = config.params || {}
    const all = row.messages.filter(item => !beforeSequence || item.sequence < beforeSequence)
    const messages = all.slice(-limit), hasMore = all.length > messages.length
    return response(config, { ...this.summary(row), messages, hasMore, limit,
      nextBeforeSequence: hasMore ? messages[0].sequence : null })
  }
  commit(config, body, data) {
    const row = this.owned(config, body.conversationId)
    if (row.receipts.has(body.clientRequestId)) return row.receipts.get(body.clientRequestId)
    const now = new Date(1800000000000 + ++this.sequence * 1000).toISOString()
    for (const [role, content] of [['user', body.message], ['assistant', data.message]]) {
      row.messages.push({ id: ++this.sequence, sequence: ++row.messageCount, role, content,
        createdAt: now, clientRequestId: body.clientRequestId,
        sources: role === 'assistant' ? (data.sources || []) : [],
        ...(role === 'assistant' ? {
          status: data.status, error_code: data.error_code,
          user_message: data.user_message, retryable: data.retryable,
          completion_status: data.completion_status,
        } : {}) })
    }
    row.updatedAt = now
    const result = { ...data, conversationId: row.id, requestId: body.clientRequestId }
    row.receipts.set(body.clientRequestId, result); return result
  }
}
module.exports = { InspectionServer, root, response, fail, TOKEN1, TOKEN2, testToken }
