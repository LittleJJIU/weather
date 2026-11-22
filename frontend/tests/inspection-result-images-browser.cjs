// Real Vue/Chromium, isolated authenticated HTTP fixtures; no SegMAN/GPU claim.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const assert = require('node:assert/strict')
const { TOKEN1 } = require('./inspection-server-fixture.cjs')
const origin = 'http://127.0.0.1:5191'
const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5191', '--strictPort'],
  { stdio: 'ignore', cwd: require('node:path').resolve(__dirname, '..') })
async function main() {
  let browser, failOverlay = true, imageRequests = 0
  const original = { id: 'a'.repeat(32), name: 'original.png', kind: 'image', source: 'upload', size: 80, mime: 'image/png', metadata: {}, available: true }
  const overlay = { ...original, id: 'b'.repeat(32), name: 'segmentation.png', metadata: { derived: true, sourceAttachment: original } }
  const row = { id: 'image-conversation', title: '检测图片', messageCount: 2, createdAt: new Date().toISOString(), updatedAt: new Date().toISOString() }
  const messages = ['user', 'assistant'].map((role, i) => ({ id: i + 1, sequence: i + 1, role,
    content: i ? '**检测指标**\n最小宽度：2.00 px\n裂缝像素数量：10' : '检测图片', createdAt: row.createdAt,
    clientRequestId: 'image-test', sources: [], attachments: [i ? overlay : original] }))
  try {
    for (let i = 0; i < 60; i++) {
      try { if ((await fetch(origin)).ok) break } catch {}
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    browser = await chromium.launch({ headless: true })
    const context = await browser.newContext()
    await context.addInitScript(token => {
      localStorage.setItem('token', token)
      window.revokedBlobs = []
      const revoke = URL.revokeObjectURL.bind(URL)
      URL.revokeObjectURL = url => { window.revokedBlobs.push(url); revoke(url) }
    }, TOKEN1)
    await context.route('**/api/v1/**', async route => {
      const req = route.request(), path = new URL(req.url()).pathname
      const send = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
      if (path.endsWith('/auth/me')) return send({ id: 1, username: 'image-test', role: 'user' })
      if (path.endsWith('/auth/refresh')) return send({ access_token: TOKEN1 })
      const root = '/api/v1/agent/inspection'
      if (path === root + '/conversations') return send({ items: [row], total: 1, offset: 0, limit: 20, hasMore: false })
      if (path === root + '/conversations/' + row.id) return send({ ...row, messages, hasMore: false })
      if (path === root + '/attachments') return send({ items: [] })
      if (path.endsWith('/content')) {
        assert.match(req.headers().authorization, /^Bearer /)
        imageRequests++
        if (path.includes(overlay.id) && failOverlay) { failOverlay = false; return send({ detail: { message: '模拟加载失败' } }, 503) }
        return route.fulfill({ contentType: 'image/png', body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jP1kAAAAASUVORK5CYII=', 'base64') })
      }
      return send({}, 404)
    })
    const page = await context.newPage()
    await page.goto(origin + '/agent/inspection')
    console.log('checking thumbnail retry')
    await page.getByRole('button', { name: '重新加载', exact: true }).click()
    const images = page.locator('.inspection-result-images img')
    await images.nth(1).waitFor()
    await page.waitForFunction(() => [...document.querySelectorAll('.inspection-result-images img')].every(i => i.complete && i.naturalWidth))
    assert.equal(await images.count(), 2)
    assert.equal(await page.locator('.detection-metrics').count(), 1)
    assert.ok(await page.evaluate(() => window.revokedBlobs.length) >= 1)
    await page.getByRole('button', { name: '预览SegMAN 分割结果', exact: true }).click()
    await page.locator('.inspection-attachment-dialog img').waitFor()
    assert.equal(await page.locator('.inspection-attachment-dialog').evaluate(el => getComputedStyle(el).backgroundImage.includes('linear-gradient')), true)
    await page.locator('.el-dialog__headerbtn').click()
    console.log('checking history reload')
    await page.reload()
    await page.locator('.inspection-result-images img').nth(1).waitFor()
    await page.getByRole('button', { name: '新建对话', exact: true }).click()
    await page.waitForFunction(() => !document.querySelector('.inspection-result-images'))
    assert.ok(await page.evaluate(() => window.revokedBlobs.length) >= 2)
    assert.ok(imageRequests >= 5)
    console.log('PASS: private original/overlay thumbnails, failed-load retry, preview theme, history refresh, Blob cleanup')
  } finally { await browser?.close(); vite.kill('SIGTERM') }
}
main().catch(error => { console.error(error); process.exitCode = 1; vite.kill('SIGTERM') })
