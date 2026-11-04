// Short Chromium UI check with synthetic media and mocked business/model APIs.
// Start the existing frontend first. No real model, camera or business DB calls.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { TOKEN1 } = require('./inspection-server-fixture.cjs')

async function main() {
  if (!process.argv.includes('--run')) { console.log('Use --run with an existing frontend server.'); return }
  const origin = process.env.TRAFFIC_BROWSER_ORIGIN || 'http://127.0.0.1:5177'
  const fixture = process.env.TRAFFIC_BROWSER_VIDEO
  assert.ok(fixture && fs.statSync(fixture).size < 1024 * 1024, 'Provide a small synthetic MP4 via TRAFFIC_BROWSER_VIDEO')
  const video = fs.readFileSync(fixture)
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a4TcAAAAASUVORK5CYII=', 'base64')
  const eventAttachment = { id: 'event-7', name: '事件7证据.mp4', kind: 'video', size: video.length, source: 'event', eventId: 7 }
  const browser = await chromium.launch({ headless: true, channel: process.env.TRAFFIC_BROWSER_CHANNEL || 'msedge' })
  let chatCount = 0, uploadCount = 0, previewCount = 0, ruleSaves = 0, trackingReads = 0
  const errors = []
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
    await context.addInitScript(token => {
      localStorage.setItem('token', token)
      window.WebSocket = class {
        static OPEN = 1
        readyState = 1
        constructor() { setTimeout(() => this.onopen?.({}), 0) }
        send() {}
        close() { this.readyState = 3 }
      }
    }, TOKEN1)
    await context.route('**/datasets/events/**', route => {
      const range = /^bytes=(\d+)-(\d*)$/.exec(route.request().headers().range || '')
      if (!range) return route.fulfill({ contentType: 'video/mp4', headers: { 'Accept-Ranges': 'bytes' }, body: video })
      const start = Number(range[1]), end = Math.min(Number(range[2] || video.length - 1), video.length - 1)
      return route.fulfill({ status: 206, contentType: 'video/mp4', headers: {
        'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${start}-${end}/${video.length}`
      }, body: video.subarray(start, end + 1) })
    })
    await context.route('**/api/v1/**', async route => {
      const request = route.request(), url = new URL(request.url()), pathname = url.pathname
      const json = data => route.fulfill({ contentType: 'application/json', body: JSON.stringify(data) })
      if (pathname === '/api/v1/auth/me') return json({ id: 1, username: 'synthetic-review-user', role: 'admin' })
      if (pathname === '/api/v1/events/7/tracking') {
        trackingReads++
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        return json({ eventId: 7, available: true, mode: 'tracked', fps: 30, triggerSeconds: 1,
          legacyAnnotated: false, note: 'T1 仅指示待核对车辆。', frames: Array.from({ length: 60 }, (_, frameIndex) => ({
            frameIndex, timestampSeconds: frameIndex/30, bbox: frameIndex === 30 ? null : [.25, .25, .75, .75],
            state: frameIndex === 30 ? 'missing' : 'observed' })) })
      }
      if (pathname === '/api/v1/settings/camera-rules/test-camera') {
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        if (request.method() === 'PUT') {
          ruleSaves++
          assert.equal(request.postDataJSON().traffic_scene, 'road')
          return json({ ...request.postDataJSON(), device_id: 'test-camera' })
        }
        return json({ version: 2, device_id: 'test-camera', traffic_scene: 'road', regions: [], lines: [] })
      }
      if (pathname.endsWith('/rule-preview')) return route.fulfill({ contentType: 'image/png', body: png })
      if (pathname === '/api/v1/devices/') return json([])
      if (pathname === '/api/v1/events/') return json({ items: [{ id: 7, title: '违规停车', type: 'warning', status: 'pending',
        timestamp: '2026-11-04T10:00:00', video_path: '/datasets/events/synthetic.mp4', location: '合成测试道路' }] })
      if (pathname === '/api/v1/agent/status') return json({ enabled: true, model: 'synthetic-qwen', timeoutSeconds: 30,
        toolsEnabled: true, maxMessageChars: 4000, status: 'configured' })
      if (pathname === '/api/v1/agent/events/7/review') {
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        return json({ attachment: eventAttachment, prompt: '请复核事件 #7，并引用可见证据和录像内时间点。' })
      }
      if (pathname === '/api/v1/agent/attachments') {
        uploadCount++
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        assert.equal(url.search, '')
        assert.ok(request.postDataBuffer().length > 0)
        return json({ id: 'b'.repeat(32), name: decodeURIComponent(request.headers()['x-attachment-name']),
          kind: 'image', size: png.length, source: 'upload' })
      }
      if (/^\/api\/v1\/agent\/attachments\/[^/]+\/content$/.test(pathname)) {
        previewCount++
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        return route.fulfill({ contentType: pathname.includes('event-7') ? 'video/mp4' : 'image/png',
          body: pathname.includes('event-7') ? video : png })
      }
      if (pathname === '/api/v1/agent/chat') {
        chatCount++
        const body = request.postDataJSON()
        assert.ok(body.attachmentIds?.length)
        assert.ok(!JSON.stringify(body).includes('/datasets/'))
        return json({ conversationId: 'synthetic-review', requestId: body.clientRequestId,
          message: '证据不足。请结合原录像核对，不能仅凭系统标签确认违规。', toolsUsed: [], model: 'synthetic-qwen',
          evidence: body.attachmentIds.includes('event-7') ? [{ ...eventAttachment, durationSeconds: 2,
            frames: [{ index: 1, timestampSeconds: 0 }, { index: 2, timestampSeconds: 1.25 }], note: '本次抽取2帧，时间点为录像内相对时间。' }] : [] })
      }
      return json({})
    })
    const page = await context.newPage()
    page.on('pageerror', error => errors.push(error.message))
    await page.goto(origin + '/')
    await page.locator('.event-card').click()
    const targetToggle = page.getByRole('button', { name: '隐藏目标框', exact: true })
    await targetToggle.waitFor()
    // The synthetic clip is uniformly red: any yellow pixels belong to the
    // separate canvas. Seeking to a missing frame must clear the old pointer.
    const yellowPixels = () => page.locator('.evidence-target-layer').evaluate(canvas => {
      const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data
      let count = 0
      for (let i = 0; i < pixels.length; i += 4) if (pixels[i] > 180 && pixels[i + 1] > 120 && pixels[i + 2] < 150 && pixels[i + 3]) count++
      return count
    })
    await page.waitForFunction(() => document.querySelector('.ed-left video')?.readyState >= 2)
    assert.ok(await yellowPixels() > 100)
    await targetToggle.click()
    assert.equal(await yellowPixels(), 0)
    await page.getByRole('button', { name: '显示目标框', exact: true }).click()
    await page.locator('.ed-left video').evaluate(video => { video.currentTime = 1 })
    await page.waitForFunction(() => { const video = document.querySelector('.ed-left video'); return !video.seeking && Math.abs(video.currentTime - 1) < .001 })
    assert.equal(await yellowPixels(), 0)
    await page.locator('.ed-left video').evaluate(video => { video.currentTime = 1.25 })
    await page.waitForFunction(() => { const video = document.querySelector('.ed-left video'); return !video.seeking && Math.abs(video.currentTime - 1.25) < .001 })
    assert.ok(await yellowPixels() > 100)
    const readsAtPause = trackingReads
    const evidenceOutput = path.resolve(__dirname, '../../.runtime/qa/traffic-review')
    fs.mkdirSync(evidenceOutput, { recursive: true })
    await page.screenshot({ path: path.join(evidenceOutput, 'target-overlay.png') })
    await page.locator('.ed-left video').evaluate(async video => { video.muted = true; await video.play() })
    await page.waitForTimeout(150)
    await page.locator('.ed-left video').evaluate(video => video.pause())
    assert.equal(trackingReads, readsAtPause, 'Tracking metadata is fetched once, never polled during playback')
    await page.getByRole('button', { name: '智能复核', exact: true }).click()
    await page.waitForURL('**/agent/traffic')
    await page.waitForFunction(() => document.querySelector('textarea')?.value.includes('复核事件 #7'))
    assert.equal(chatCount, 0, 'Preparing a draft must never send a model request')
    assert.equal(await page.locator('.composer-area .attachment-card').count(), 1)
    await page.locator('textarea').fill('这是我修改后的问题：请核对视频证据。')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.locator('.evidence-times button').first().waitFor()
    assert.equal(chatCount, 1)
    await page.getByRole('button', { name: '帧02 · 1.250s', exact: true }).click()
    await page.waitForFunction(() => {
      const video = document.querySelector('.el-dialog video')
      return video && video.readyState >= 1 && video.currentTime > 1.2
    })
    await page.getByRole('button', { name: '隐藏目标框', exact: true }).waitFor()
    assert.ok(await yellowPixels() > 100)
    await page.locator('.el-dialog__headerbtn').click()
    await page.locator('.composer-area .attachment-remove').click()
    await page.locator('input[type=file]').setInputFiles({ name: '合成图片.png', mimeType: 'image/png', buffer: png })
    await page.waitForFunction(() => document.querySelector('.composer-area .attachment-name')?.textContent.includes('合成图片'))
    assert.equal(uploadCount, 1)
    assert.equal(chatCount, 1, 'Uploading must wait for explicit user send')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.waitForFunction(() => document.querySelectorAll('.agent-message.assistant').length === 2)
    assert.equal(chatCount, 2)
    const output = path.resolve(__dirname, '../../.runtime/qa/traffic-review')
    fs.mkdirSync(output, { recursive: true })
    assert.ok((await page.locator('.agent-workbench').boundingBox()).width >= 1300, 'Use the available desktop width')
    await page.screenshot({ path: path.join(output, 'desktop.png') })
    await page.reload()
    await page.getByRole('button', { name: '帧02 · 1.250s', exact: true }).waitFor()
    assert.equal(chatCount, 2, 'Reloading must not resend review requests')
    await page.setViewportSize({ width: 760, height: 900 })
    if (await page.locator('.sidebar-scrim').isVisible()) await page.locator('.sidebar-scrim').click()
    const composer = await page.locator('.composer-box').boundingBox()
    const send = await page.locator('.send-button').boundingBox()
    assert.ok(composer && composer.x >= 0 && composer.x + composer.width <= 761)
    assert.ok(send && send.y + send.height <= 900 && send.x + send.width <= 761)
    await page.screenshot({ path: path.join(output, 'narrow.png') })
    // Mount the actual rule editor against mocked HTTP to verify that both
    // loading and saving now use the authenticated request instance.
    await page.evaluate(async () => {
      const { createApp } = await import('/node_modules/.vite/deps/vue.js')
      const { default: Editor } = await import('/src/components/CameraRuleEditor.vue')
      const element = document.createElement('div')
      document.body.appendChild(element)
      const app = createApp(Editor, { modelValue: true, device: { id: 'test-camera', name: '合成规则测试' } })
      app.mount(element)
      window.__trafficRuleTest = { app, element }
    })
    await page.locator('.cre-mask').waitFor()
    const saved = page.waitForResponse(response => response.request().method() === 'PUT'
      && response.url().includes('/settings/camera-rules/test-camera'))
    await page.locator('.cre-mask .save-btn').click()
    assert.equal((await saved).status(), 200)
    assert.equal(ruleSaves, 1)
    await page.evaluate(() => { window.__trafficRuleTest.app.unmount(); window.__trafficRuleTest.element.remove() })
    assert.deepEqual(errors, [])
    console.log(JSON.stringify({ ok: true, draft_without_send: true, explicit_sends: chatCount,
      uploads: uploadCount, authenticated_previews: previewCount, timestamp_seek: true, restored_evidence: true,
      responsive_layout: true, authenticated_rule_saves: ruleSaves, target_overlay_toggle: true,
      missing_target_cleared: true, tracking_reads: trackingReads }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
