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
  let investigationsSent = 0, investigationReads = 0, boundPreviews = 0
  let investigationRequestId = ''
  let investigationsEnabled = false
  let screenshotOnlyEvent = false
  let situationQueries = 0
  let diagnosticQueries = 0, diagnosticPreviews = 0
  let chatJobsEnabled = false, jobPosts = 0, jobReads = 0, jobId = '', jobCanComplete = false
  let serverConversations = false, produceServerAnswer = false, persistedPosts = 0, imports = 0
  let serverSubmitDrop = 'ack'
  const persistedRequestIds = new Map()
  const serverHistory = new Map()
  const persistedQuestion = '测试服务器权威会话'
  const persistedAnswer = '这条回答只从服务器会话恢复。'
  const unsentQuestion = '重试未获确认的服务器问答'
  const unsentAnswer = '重发沿用了原请求编号。'
  let diagnosticJpeg
  const situationQuestion = '比较西口 11 月 2 日早高峰和东口 11 月 6 日下午的拥堵，并解释变化。'
  const followUp = '把西口改到中午，保留东口的对比时间。'
  const diagnosticQuestion = '西口画面有人但是没框，帮我看一下推理和显示哪里有问题。'
  const diagnosticFollowUp = '同一路最近的统计有写进去吗？'
  const diagnosticFrame = 'd'.repeat(32)
  const primaryScope = { deviceId: 'cam-a', start: '2026-11-02T07:40:00+08:00', end: '2026-11-02T08:40:00+08:00' }
  const comparisonScope = { deviceId: 'cam-b', start: '2026-11-06T14:10:00+08:00', end: '2026-11-06T15:10:00+08:00' }
  const investigationId = 'c'.repeat(32)
  const investigation = {
    id: investigationId, eventId: 7, question: '', status: 'queued', stage: 'queued',
    createdAt: '2026-11-04T02:00:00Z', updatedAt: '2026-11-04T02:00:00Z',
    event: { kind: '拥堵预警', ruleSource: 'event_snapshot', ruleSnapshotId: 'a'.repeat(64),
      directions: [{ label: 'D1', lane: 'L1', imageDirection: '上方', start: [.5, .8], end: [.5, .2] }] },
    citedFrames: [], result: null,
  }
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
      if (pathname === '/api/v1/auth/refresh') return json({ access_token: TOKEN1 })
      if (pathname === '/api/v1/auth/me') return json({ id: 1, username: 'synthetic-review-user', role: 'admin' })
      if (pathname === '/api/v1/events/7/tracking') {
        trackingReads++
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        return json({ eventId: 7, available: true, mode: 'tracked', fps: 30, triggerSeconds: 1,
          legacyAnnotated: false, note: '黄色框提示待核对车辆。', frames: Array.from({ length: 60 }, (_, frameIndex) => ({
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
      if (pathname === '/api/v1/events/') return json({ items: [{ id: 7, title: investigationsEnabled ? '拥堵预警' : '违规停车',
        type: 'warning', status: 'pending',
        timestamp: '2026-11-04T10:00:00', location: '合成测试道路',
        ...(screenshotOnlyEvent ? { snapshot_path: '/datasets/events/synthetic.png' }
          : { video_path: '/datasets/events/synthetic.mp4' }) }] })
      if (pathname === '/api/v1/agent/status') return json({ enabled: true, model: 'synthetic-qwen', timeoutSeconds: 30,
        toolsEnabled: true, maxMessageChars: 4000, status: 'configured', investigationsEnabled, chatJobsEnabled, serverConversations })
      if (pathname === '/api/v1/agent/conversations') {
        return json([...serverHistory.values()].map(({ turns, ...summary }) => summary))
      }
      if (pathname === '/api/v1/agent/conversations/import') {
        const body = request.postDataJSON()
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        assert.ok(body.messages.every(message => !message.evidence && !message.toolsUsed))
        if (!serverHistory.has(body.id)) {
          imports++
          serverHistory.set(body.id, { id: body.id, title: body.title, createdAt: body.createdAt, updatedAt: Date.now(),
            turns: body.messages.map(message => ({ ...message, source: 'imported', status: 'completed' })) })
        }
        return json(serverHistory.get(body.id))
      }
      if (pathname.startsWith('/api/v1/agent/conversations/')) {
        const id = pathname.split('/').at(-1)
        return serverHistory.has(id) ? json(serverHistory.get(id)) : route.fulfill({ status: 404, body: '' })
      }
      if (pathname === '/api/v1/agent/events/7/review') {
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        const attachment = screenshotOnlyEvent
          ? { ...eventAttachment, name: '事件7证据.png', kind: 'image', size: png.length } : eventAttachment
        return json({ attachment, prompt: investigationsEnabled
          ? '请复核事件 #7 的整体交通状态，并引用可见证据。' : '请复核事件 #7，并引用可见证据。' })
      }
      assert.ok(!pathname.startsWith('/api/v1/agent/situation'), 'Situation queries must use the normal chat endpoint')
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
      if (pathname === `/api/v1/agent/diagnostics/frames/${diagnosticFrame}`) {
        diagnosticPreviews++
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        return route.fulfill({ contentType: 'image/jpeg', body: diagnosticJpeg })
      }
      if (pathname === '/api/v1/agent/chat') {
        const body = request.postDataJSON()
        if (body.message === diagnosticQuestion || body.message === diagnosticFollowUp) {
          diagnosticQueries++
          assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
          const follow = body.message === diagnosticFollowUp
          assert.deepEqual(body.diagnosticDevices, follow ? ['cam-a'] : undefined)
          assert.equal(body.attachmentIds, undefined)
          assert.equal(body.conversationId, follow ? 'synthetic-diagnostic' : undefined)
          const stamp = '2026-11-07T10:00:00+08:00'
          return json({ conversationId: 'synthetic-diagnostic', requestId: body.clientRequestId,
            message: follow ? '西口已经写入统计。' : '推理帧为空，先核对画面与类别配置。',
            trafficDiagnostics: [{ checked_at: stamp, start: '2026-11-07T09:45:00+08:00', end: stamp, historical: false,
              camera_count: 1, omitted_cameras: 0, target_class: follow ? undefined : 'person',
              visual_status: follow ? 'not_requested' : 'attached',
              visual: follow ? undefined : { device_id: 'cam-a', kind: 'matched', frame_id: 88,
                captured_at: stamp, preview_id: diagnosticFrame },
              cameras: [{ id: 'cam-a', name: '西口', configured_status: 'online', configured_model: '2d', ai_enabled: true,
                findings: [{ stage: follow ? 'traffic_stats' : 'inference', code: follow ? 'written' : 'successful_empty',
                  message: follow ? '交通统计已有样本。' : '推理成功，当前输出为零。', severity: 'info' }],
                stages: { inference: { status: 'ok', frame_id: 88, captured_at: stamp, detector_counts: {},
                  tracked_counts: {} } },
                persisted: { traffic_stats: { status: 'ok', count: 12, latest_at: stamp } } }] }] })
        }
        if (body.message === situationQuestion || body.message === followUp) {
          assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
          situationQueries++
          const continuing = body.message === followUp
          if (continuing) {
            assert.deepEqual(body.situationScopes, [{ primary: primaryScope, comparison: comparisonScope }])
            assert.equal(body.conversationId, 'synthetic-situation')
          } else {
            assert.equal(body.situationScopes, undefined)
          }
          const window = (scope, name, samples) => ({
            device: { id: scope.deviceId, name }, start: scope.start, end: scope.end, expectedMinutes: 60,
            sampledMinutes: samples, meanScore: samples ? 0 : null, latestSampleAt: samples ? scope.start : null,
            alertCount: samples ? 0 : 1,
            alerts: samples ? [] : [{ id: 7, timestamp: scope.start, occupancy: .42, slowRatio: .83, hasEvidence: true }],
            buckets: [{ offsetMinutes: 0, durationMinutes: 60, sampledMinutes: samples, meanScore: samples ? 0 : null }],
          })
          const main = continuing ? { ...primaryScope, start: '2026-11-02T12:00:00+08:00', end: '2026-11-02T13:00:00+08:00' } : primaryScope
          return json({ conversationId: 'synthetic-situation', requestId: body.clientRequestId,
            message: continuing ? '已将西口改到中午，东口时段保持原设定。' : '采样覆盖不同，目前只能核对记录到的告警。',
            situations: [{ timezone: 'Asia/Shanghai', queriedAt: '2026-11-07T10:00:00+08:00',
              primary: window(main, '西口', 0), comparison: window(comparisonScope, '东口', 1),
              scoreComparison: { matchedMinutes: 0, primaryMean: null, comparisonMean: null, difference: null },
              notes: ['没有成对采样，评分差值不可计算。'] }] })
        }
        chatCount++
        assert.ok(body.attachmentIds?.length)
        assert.ok(!JSON.stringify(body).includes('/datasets/'))
        return json({ conversationId: 'synthetic-review', requestId: body.clientRequestId,
          message: '证据不足。请结合原录像核对，不能仅凭系统标签确认违规。', toolsUsed: [], model: 'synthetic-qwen',
          evidence: body.attachmentIds.includes('event-7') ? [{ ...eventAttachment, durationSeconds: 2,
            frames: [{ index: 1, timestampSeconds: 0 }, { index: 2, timestampSeconds: 1.25 }], note: '本次抽取2帧，时间点为录像内相对时间。' }] : [] })
      }
      if (pathname === '/api/v1/agent/chat/requests') {
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        if (serverConversations) {
          const body = request.postDataJSON(), now = Date.now()
          const previouslySent = persistedRequestIds.get(body.message)
          if (previouslySent) assert.equal(body.clientRequestId, previouslySent)
          persistedRequestIds.set(body.message, body.clientRequestId)
          if (serverSubmitDrop === 'before_server') {
            serverSubmitDrop = ''
            return route.abort('failed')
          }
          persistedPosts++
          assert.equal(body.history, undefined)
          assert.ok([persistedQuestion, unsentQuestion].includes(body.message))
          serverHistory.set(body.conversationId, { id: body.conversationId, title: body.conversationTitle,
            createdAt: now, updatedAt: now, turns: [{ id: body.messageId, requestId: body.clientRequestId,
              role: 'user', source: 'traffic', content: body.message, createdAt: now, status: 'pending' }] })
          if (serverSubmitDrop === 'ack') {
            serverSubmitDrop = ''
            return route.abort('failed')
          }
          return json({ requestId: body.clientRequestId, status: 'running', stage: 'model' })
        }
        jobPosts++
        jobId = request.postDataJSON().clientRequestId
        // The server accepted the request, but its acknowledgement never reached the browser.
        return route.abort('failed')
      }
      if (pathname.startsWith('/api/v1/agent/chat/requests/')) {
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        if (serverConversations) {
          const id = pathname.split('/').at(-1)
          const conversation = [...serverHistory.values()].find(row => row.turns[0]?.requestId === id)
          if (!conversation) return route.fulfill({ status: 404, body: '' })
          const turn = conversation.turns[0]
          if (produceServerAnswer) {
            turn.status = 'completed'
            turn.updatedAt = Date.now()
            turn.result = { conversationId: conversation.id, requestId: id,
              message: turn.content === persistedQuestion ? persistedAnswer : unsentAnswer, model: 'fixture' }
          }
          return json({ requestId: id, status: produceServerAnswer ? 'completed' : 'running', stage: 'model',
            result: turn.result })
        }
        assert.equal(pathname.split('/').at(-1), jobId)
        jobReads++
        if (jobReads === 1) return route.fulfill({ status: 502, body: '' })
        return json({ requestId: jobId, status: jobCanComplete ? 'completed' : 'running', stage: 'model',
          result: jobCanComplete ? { conversationId: 'recovered-chat', requestId: jobId,
            message: '从同一次问答任务取回结果。', model: 'synthetic-qwen' } : null })
      }
      if (pathname.startsWith('/api/v1/agent/workflows/runs')) {
        assert.equal(request.headers().authorization, 'Bearer ' + TOKEN1)
        if (pathname.endsWith('/evidence')) {
          boundPreviews++
          return route.fulfill({ contentType: 'video/mp4', body: video })
        }
        if (pathname.endsWith(investigationId)) {
          investigationReads++
          if (investigationReads >= 2) {
            investigation.status = 'completed'
            investigation.stage = 'finished'
            investigation.citedFrames = [2]
            investigation.result = { conversationId: investigationId, requestId: investigationRequestId,
              message: '已完成合成事件复核。', evidence: [{ ...eventAttachment, note: '测试采样',
              frames: [{ index: 1, timestampSeconds: 0 }, { index: 2, timestampSeconds: 1.25 }] }] }
          }
          return json(investigation)
        }
        if (request.method() === 'POST') {
          investigationsSent++
          const body = request.postDataJSON()
          assert.equal(body.eventId, 7)
          assert.match(body.question, /复核事件 #7/)
          assert.ok(body.clientRequestId)
          assert.deepEqual(Object.keys(body).sort(), ['clientRequestId', 'eventId', 'question'])
          investigation.question = body.question
          investigationRequestId = body.clientRequestId
          return json(investigation)
        }
        return json(investigationsSent ? [investigation] : [])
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
    await page.getByRole('button', { name: '事件复核', exact: true }).click()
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
    investigationsEnabled = true
    await page.goto(origin + '/')
    await page.locator('.event-card').click()
    const reviewButton = page.getByRole('button', { name: '事件复核', exact: true })
    assert.equal(await reviewButton.count(), 1)
    await reviewButton.click()
    await page.waitForURL('**/agent/traffic')
    await page.waitForFunction(() => document.querySelector('.agent-workbench textarea')?.value.includes('整体交通状态'))
    assert.equal(await page.locator('.composer-area .attachment-card').count(), 1)
    assert.equal(await page.locator('.investigation-workspace').count(), 0)
    assert.equal(investigationsSent, 0)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('已完成合成事件复核。', { exact: true }).waitFor()
    await page.reload()
    await page.getByText('已完成合成事件复核。', { exact: true }).waitFor()
    assert.equal(investigationsSent, 1, 'Reloading must recover the saved W1 result without resubmitting')
    await page.getByRole('button', { name: '帧 2 · 1.250s', exact: true }).click()
    await page.waitForFunction(() => document.querySelector('.el-dialog video')?.currentTime > 1.2)
    assert.equal(boundPreviews, 1)
    await page.locator('.el-dialog__headerbtn').click()
    await page.getByRole('button', { name: '复核记录', exact: true }).click()
    await page.getByRole('button', { name: /事件 #7.*拥堵预警/ }).click()
    await page.waitForURL(url => url.searchParams.get('run') === investigationId)
    await page.getByText('已完成合成事件复核。', { exact: true }).waitFor()
    screenshotOnlyEvent = true
    await page.goto(origin + '/')
    await page.locator('.event-card').click()
    await reviewButton.click()
    await page.locator('.composer-area .attachment-card').waitFor()
    assert.match(await page.locator('.composer-area .attachment-name').textContent(), /证据\.png/)
    assert.equal(investigationsSent, 1, 'A screenshot opens a review draft without submitting a video task')
    screenshotOnlyEvent = false
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(origin + '/agent/traffic?investigations=1&investigateEvent=7')
    await page.waitForURL('**/agent/traffic')
    await page.waitForFunction(() => document.querySelector('.agent-workbench textarea')?.value.includes('整体交通状态'))
    assert.equal(await page.getByRole('button', { name: '态势分析', exact: true }).count(), 0)
    await page.getByRole('button', { name: '新建对话', exact: true }).click()
    await page.locator('.agent-workbench textarea').fill(situationQuestion)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    const situationCard = page.getByRole('region', { name: '拥堵态势结果' }).last()
    await situationCard.getByText('无采样', { exact: true }).waitFor()
    await situationCard.getByText('0.00 / 10', { exact: true }).waitFor()
    await page.reload()
    await situationCard.getByText('无采样', { exact: true }).waitFor()
    assert.equal(situationQueries, 1)
    await page.locator('.agent-workbench textarea').fill(followUp)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await situationCard.locator('.situation-range').filter({ hasText: '2026/11/02 12:00' }).waitFor()
    assert.equal(situationQueries, 2)
    await situationCard.getByText('最近 1 条告警证据').click()
    await situationCard.getByRole('button', { name: '复核 #7' }).click()
    await page.waitForURL('**/agent/traffic')
    await page.waitForFunction(() => document.querySelector('.agent-workbench textarea')?.value.includes('整体交通状态'))
    await page.getByRole('button', { name: '新建对话', exact: true }).click()
    diagnosticJpeg = await page.evaluate(() => document.createElement('canvas').toDataURL('image/jpeg').split(',')[1])
    diagnosticJpeg = Buffer.from(diagnosticJpeg, 'base64')
    await page.locator('.agent-workbench textarea').fill(diagnosticQuestion)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    const diagnostic = page.getByRole('region', { name: '链路诊断结果' }).last()
    await diagnostic.getByText('推理成功，当前输出为零。', { exact: false }).waitFor()
    await diagnostic.getByText('查看链路证据', { exact: true }).click()
    await diagnostic.getByText('12 条', { exact: false }).waitFor()
    await diagnostic.getByRole('button', { name: '查看原始帧' }).click()
    await diagnostic.getByRole('img', { name: /诊断帧 88/ }).waitFor()
    await page.waitForFunction(() => document.querySelector('.diagnostic-card img')?.naturalWidth > 0)
    assert.equal(diagnosticPreviews, 1)
    await page.reload()
    await diagnostic.getByText('推理成功，当前输出为零。', { exact: false }).waitFor()
    await page.locator('.agent-workbench textarea').fill(diagnosticFollowUp)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await diagnostic.getByText('交通统计已有样本。', { exact: false }).waitFor()
    assert.equal(diagnosticQueries, 2)
    chatJobsEnabled = true
    await page.reload()
    await page.getByRole('button', { name: '新建对话', exact: true }).click()
    await page.locator('.agent-workbench textarea').fill('查询交通监测系统怎样记录车辆。')
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('正在分析问题…', { exact: true }).waitFor()
    assert.equal(jobPosts, 1)
    jobCanComplete = true
    await page.reload()
    await page.getByText('从同一次问答任务取回结果。', { exact: true }).waitFor()
    assert.equal(jobPosts, 1, 'an accepted request must not be sent to the server again')
    assert.ok(jobReads >= 3)
    serverConversations = true
    await page.reload()
    const importButton = page.getByRole('button', { name: '导入本地聊天', exact: true })
    await importButton.waitFor()
    assert.equal(imports, 0, 'legacy history must remain on the browser until import is requested')
    await importButton.click()
    await importButton.waitFor({ state: 'hidden' })
    assert.ok(imports > 0)
    await page.getByRole('button', { name: '新建对话', exact: true }).click()
    await page.locator('.agent-workbench textarea').fill(persistedQuestion)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('正在恢复问答连接…', { exact: true }).waitFor()
    produceServerAnswer = true
    await page.reload()
    await page.getByText(persistedAnswer, { exact: true }).waitFor()
    assert.equal(persistedPosts, 1)
    serverSubmitDrop = 'before_server'
    await page.getByRole('button', { name: '新建对话', exact: true }).click()
    await page.locator('.agent-workbench textarea').fill(unsentQuestion)
    await page.getByRole('button', { name: '发送消息', exact: true }).click()
    await page.getByText('正在恢复问答连接…', { exact: true }).waitFor()
    await page.reload()
    await page.getByText(unsentAnswer, { exact: true }).waitFor()
    assert.equal(persistedPosts, 2)
    const mirrored = await page.evaluate(answer => Object.entries(localStorage).some(
      ([key, value]) => key.startsWith('weather:agent:') && value.includes(answer)), persistedAnswer)
    assert.equal(mirrored, false, 'server conversation messages must not be cached as local history')
    await page.reload()
    await page.getByText(unsentAnswer, { exact: true }).waitFor()
    assert.equal(persistedPosts, 2)
    assert.deepEqual(errors, [])
    console.log(JSON.stringify({ ok: true, draft_without_send: true, explicit_sends: chatCount,
      uploads: uploadCount, authenticated_previews: previewCount, timestamp_seek: true, restored_evidence: true,
      responsive_layout: true, authenticated_rule_saves: ruleSaves, target_overlay_toggle: true,
      missing_target_cleared: true, tracking_reads: trackingReads, persisted_investigation: true,
      bound_previews: boundPreviews, screenshot_review: true, legacy_review_link_redirects_to_chat: true,
      conversational_situation_query: true, situation_scope_in_followup: true,
      conversational_diagnostics: true, retained_diagnostic_card: true, authenticated_diagnostic_frame: true,
      detached_chat_recovered: true, no_duplicate_model_call: true,
      server_conversation_recovered: true, explicit_history_import: true }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
