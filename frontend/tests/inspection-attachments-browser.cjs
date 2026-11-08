// Actual Chromium/Vue UI against explicit isolated HTTP fixtures. No production data/GPU.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const assert = require('node:assert/strict')
const { TOKEN1 } = require('./inspection-server-fixture.cjs')
const origin = 'http://127.0.0.1:5189'
const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5189', '--strictPort'],
  { stdio: 'ignore', cwd: require('node:path').resolve(__dirname, '..') })
async function main() {
  let browser
  const row = { id: 'browser-conversation', title: '附件会话', messageCount: 0, messages: [],
    createdAt: new Date().toISOString(), updatedAt: new Date().toISOString() }
  const files = new Map(); let nextId = 0, failOnce = true, lastBody
  try {
    for (let attempt = 0; attempt < 60; attempt++) {
      try { if ((await fetch(origin)).ok) break } catch {}
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    browser = await chromium.launch({ headless: true })
    const context = await browser.newContext()
    await context.addInitScript(token => localStorage.setItem('token', token), TOKEN1)
    await context.route('**/api/v1/**', async route => {
      const request = route.request(), url = new URL(request.url()), path = url.pathname
      const send = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
      if (path.endsWith('/auth/me')) return send({ id: 1, username: 'attachment-browser-user', role: 'user' })
      if (path.endsWith('/auth/refresh')) return send({ access_token: TOKEN1 })
      const root = '/api/v1/agent/inspection'
      if (path === root + '/conversations') {
        if (request.method() === 'POST') return send(row, 201)
        return send({ items: [row], total: 1, offset: 0, limit: 20, hasMore: false })
      }
      if (path === root + '/conversations/' + row.id) return send({ ...row, hasMore: false, nextBeforeSequence: null })
      if (path === root + '/attachments') {
        if (request.method() === 'POST') {
          if (failOnce) { failOnce = false; return send({ detail: { code: 'attachment_busy', message: '模拟上传失败，可重试。' } }, 503) }
          const file = { id: (++nextId).toString(16).padStart(32, '0'), name: decodeURIComponent(request.headers()['x-file-name']),
            kind: 'text', source: 'upload', size: request.postDataBuffer().length, mime: 'text/plain', metadata: {}, available: true }
          files.set(file.id, file); return send(file, 201)
        }
        return send({ items: [...files.values()].filter(file => !file.linked) })
      }
      if (path.startsWith(root + '/attachments/')) {
        const id = path.split('/')[6]
        if (!files.has(id)) return send({ detail: { message: '文件不可访问' } }, 404)
        if (request.method() === 'DELETE') { files.delete(id); return send({}) }
        return send({ attachment: files.get(id), chunks: [{ index: 0, text: '安全文本 <script>window.ATTACHMENT_INJECTED=true</script>' }] })
      }
      if (path === root + '/chat') {
        lastBody = request.postDataJSON(); row.messageCount = 2
        row.messages = ['user', 'assistant'].map((role, index) => ({ id: index + 1, sequence: index + 1, role,
          content: index ? '已根据上传片段回答。' : lastBody.message, createdAt: row.createdAt,
          clientRequestId: lastBody.clientRequestId, sources: [], attachments: index ? [] : lastBody.attachmentIds.map(id => {
            files.get(id).linked = true; return files.get(id)
          }) }))
        return send({ message: row.messages[1].content, model: 'isolated-fixture', requestId: lastBody.clientRequestId, conversationId: row.id, sources: [] })
      }
      return send({ detail: { message: '未提供此隔离测试接口' } }, 404)
    })
    const page = await context.newPage()
    await page.goto(origin + '/agent/inspection')
    const picker = page.locator('input[type=file]')
    await picker.waitFor()
    await picker.setInputFiles({ name: 'notes.md', mimeType: 'text/plain', buffer: Buffer.from('# test') })
    await page.getByRole('button', { name: '重试上传', exact: true }).click()
    await page.locator('.composer-box .attachment-preview').waitFor()
    await page.locator('.composer-box .attachment-preview').click()
    await page.locator('.el-dialog pre').waitFor()
    assert.match(await page.locator('.el-dialog pre').innerText(), /<script>/)
    assert.equal(await page.evaluate(() => !!window.ATTACHMENT_INJECTED), false)
    await page.locator('.el-dialog__headerbtn').click()
    await page.reload()
    await page.locator('.composer-box .attachment-preview').waitFor()
    await page.getByLabel('移除附件notes.md').click()
    await page.waitForFunction(() => !document.querySelector('.composer-box .attachment-card'))
    await page.locator('input[type=file]').setInputFiles({ name: 'again.txt', mimeType: 'text/plain', buffer: Buffer.from('content') })
    await page.locator('.composer-box .attachment-preview').waitFor()
    await page.locator('textarea').fill('分析附件')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('已根据上传片段回答。', { exact: true }).waitFor()
    assert.equal(lastBody.attachmentIds.length, 1)
    await page.reload()
    await page.locator('.agent-message .attachment-preview').waitFor()
    assert.equal(row.messages.length, 2)
    console.log('PASS: actual Chromium upload retry, delete, preview escaping, draft reload, send, SQL-fixture history restore')
  } finally { await browser?.close(); vite.kill('SIGTERM') }
}
main().catch(error => { console.error(error); process.exitCode = 1; vite.kill('SIGTERM') })
