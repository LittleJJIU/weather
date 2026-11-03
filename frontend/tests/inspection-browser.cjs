// Real Chromium + Vue + configured Weather API. Explicit opt-in, own sessions only.
const { chromium } = require('playwright')
const fs = require('node:fs')
const assert = require('node:assert/strict')
const origin = process.env.INSPECTION_BROWSER_ORIGIN || 'http://127.0.0.1:5173'
const credentials = process.env.INSPECTION_BROWSER_CREDENTIALS
const apiBase = process.env.INSPECTION_BROWSER_API
const shortApi = process.env.INSPECTION_BROWSER_SHORT_API
const tick = ms => new Promise(resolve => setTimeout(resolve, ms))

async function main() {
  if (!process.argv.includes('--run') || !credentials || !apiBase) {
    console.log('未执行：--run，并私下配置 INSPECTION_BROWSER_CREDENTIALS、INSPECTION_BROWSER_API。')
    process.exitCode = 2; return
  }
  if (process.env.INSPECTION_BROWSER_MEMORY_GATE) {
    const gate = process.env.INSPECTION_BROWSER_MEMORY_GATE
    assert.equal(fs.existsSync(gate) || fs.existsSync(gate + '.done'), false, 'Use a fresh memory gate path for every run')
  }
  assert.equal(fs.statSync(credentials).mode & 0o077, 0, 'Credentials file must be private')
  const accounts = JSON.parse(fs.readFileSync(credentials, 'utf8')).accounts
  const browser = await chromium.launch({ headless: true })
  const created = []
  let checks = 0
  const pass = label => { checks++; console.log('PASS:', label) }
  async function login(context, account) {
    const page = await context.newPage()
    await page.goto(origin + '/login?redirect=' + encodeURIComponent('/agent/inspection'))
    await page.locator('#username').fill(account.username)
    await page.locator('#password').fill(account.password)
    await page.getByRole('button', { name: '安全登录', exact: true }).click()
    await page.waitForURL('**/agent/inspection', { timeout: 20000 })
    await page.locator('textarea').waitFor()
    await page.waitForFunction(() => !document.querySelector('textarea').disabled)
    return page
  }
  try {
    const context = await browser.newContext()
    await context.route('**/api/v1/**', async route => {
      const url = new URL(route.request().url())
      const result = await route.fetch({ url: apiBase + url.pathname + url.search })
      await route.fulfill({ response: result })
    })
    const page = await login(context, accounts[0])
    let token = await page.evaluate(() => localStorage.getItem('token'))
    let headers = { Authorization: 'Bearer ' + token }
    const api = (method, path, data) => context.request.fetch(apiBase + '/api/v1' + path,
      { method, headers, ...(data ? { data } : {}) })
    const ensure = async (response, status = 200) => { assert.equal(response.status(), status, 'Unexpected API status'); return response.json() }
    page.on('request', request => {
      if (request.url().endsWith('/api/v1/agent/inspection/chat')) {
        assert.deepEqual(Object.keys(request.postDataJSON()).sort(), ['clientRequestId', 'conversationId', 'message'])
      }
    })
    const creation = page.waitForResponse(response => response.url().endsWith('/api/v1/agent/inspection/conversations')
      && response.request().method() === 'POST')
    await page.getByRole('button', { name: '新建对话', exact: true }).click()
    const cid = (await (await creation).json()).id
    await page.waitForFunction(expected => {
      const key = Object.keys(localStorage).find(key => key.startsWith('weather:inspection:ui:v2:'))
      return key && JSON.parse(localStorage.getItem(key)).currentId === expected && document.querySelectorAll('.agent-message').length === 0
    }, cid)
    created.push({ id: cid, headers })
    pass('real Vue login and server-generated conversation')
    async function send(text) {
      const count = await page.locator('.agent-message').count()
      await page.locator('textarea').fill(text)
      const request = page.waitForResponse(response => response.url().endsWith('/api/v1/agent/inspection/chat'), { timeout: 120000 })
      await page.getByRole('button', { name: '发送消息', exact: true }).click()
      assert.equal((await request).status(), 200, 'Real chat failed')
      await page.waitForFunction(expected => document.querySelectorAll('.agent-message').length === expected,
        count + 2, { timeout: 20000 })
    }
    for (const question of [
      '我负责阶段七独立验收巡检项目，报告请使用中文，并希望每周汇总巡检趋势。',
      '最近三天的裂缝告警', '危险的呢', '最近一周的呢', '裂缝告警',
      '先不查告警了，请简短介绍什么是机器狗巡检。', '危险的呢', '最近三天危险裂缝告警',
    ]) await send(question)
    pass('eight real UI turns including alarm follow-ups and clarification')
    let expectedMessages = 16
    if (process.env.INSPECTION_BROWSER_MEMORY_GATE) {
      const gate = process.env.INSPECTION_BROWSER_MEMORY_GATE
      fs.writeFileSync(gate, JSON.stringify({ conversationId: cid }), { mode: 0o600 })
      console.log('Waiting for scoped real-memory verification.')
      const deadline = Date.now() + 120000
      while (!fs.existsSync(gate + '.done') && Date.now() < deadline) await tick(200)
      const verified = JSON.parse(fs.readFileSync(gate + '.done', 'utf8'))
      assert.equal(verified.ok, true)
      expectedMessages = verified.expectedMessages || 16
      pass('real SQL/Redis/Chroma recovery verified before browser reload')
    }
    await page.locator('textarea').fill('刷新后仍保留的未发送草稿')
    await page.reload()
    await page.waitForFunction(expected => document.querySelectorAll('.agent-message').length === expected, Math.min(50, expectedMessages))
    if (expectedMessages > 50) {
      await page.getByRole('button', { name: '加载更早消息', exact: true }).click()
      await page.waitForFunction(expected => document.querySelectorAll('.agent-message').length === expected, expectedMessages)
      pass('real Vue older-history button restores SQL pagination fixtures without duplicates')
    }
    assert.equal(await page.locator('textarea').inputValue(), '刷新后仍保留的未发送草稿')
    pass('refresh restores MySQL transcript and independent draft')
    await page.getByRole('button', { name: '退出登录', exact: true }).click()
    await page.waitForURL('**/login?redirect=**')
    assert.equal(await page.locator('.agent-message').count(), 0)
    const again = await login(context, accounts[0]); token = await again.evaluate(() => localStorage.getItem('token'))
    headers = { Authorization: 'Bearer ' + token }
    await again.waitForFunction(expected => document.querySelectorAll('.agent-message').length === expected, Math.min(50, expectedMessages))
    pass('logout and actual password relogin restore selected server history')
    const device = await browser.newContext(), otherPage = await login(device, accounts[0])
    await otherPage.waitForFunction(expected => document.querySelectorAll('.agent-message').length === expected, Math.min(50, expectedMessages))
    pass('second isolated browser context restores same account history')
    await again.getByRole('button', { name: /^重命名：/ }).first().click()
    await again.locator('.el-message-box input').fill('步骤七浏览器验收')
    await again.getByRole('button', { name: '保存', exact: true }).click()
    await again.waitForFunction(() => document.querySelector('.session-heading').textContent.includes('步骤七浏览器验收'))
    pass('actual rename dialog updates server title')
    // Use the real paginated API and confirm stable ordering. The 16-message
    // real-model conversation supports four 4-message pages without fixtures.
    let before, sequences = []
    do {
      const data = await ensure(await api('GET', '/agent/inspection/conversations/' + cid + '?limit=4' + (before ? '&beforeSequence=' + before : '')))
      sequences.unshift(...data.messages.map(message => message.sequence)); before = data.nextBeforeSequence
      if (!data.hasMore) break
    } while (before)
    assert.deepEqual(sequences, Array.from({ length: expectedMessages }, (_, i) => i + 1))
    pass('real MySQL cursor pagination has no duplicates or omissions')
    await device.close()
    await again.getByRole('button', { name: '退出登录', exact: true }).click()
    const bpage = await login(context, accounts[1])
    assert.equal(await bpage.locator('.agent-message').count(), 0)
    const denied = await context.request.get(apiBase + '/api/v1/agent/inspection/conversations/' + cid,
      { headers: { Authorization: 'Bearer ' + await bpage.evaluate(() => localStorage.getItem('token')) } })
    assert.equal(denied.status(), 404)
    pass('actual account switch clears private UI and backend denies cross-user read')
    await context.close()
    if (shortApi) {
      const short = await browser.newContext()
      await short.route('**/api/v1/**', async route => {
        const url = new URL(route.request().url())
        const result = await route.fetch({ url: shortApi + url.pathname + url.search })
        await route.fulfill({ response: result })
      })
      const idle = await login(short, accounts[0])
      const signed = await idle.evaluate(() => localStorage.getItem('token'))
      console.log('Waiting for real short-lived JWT expiry; no credentials logged.')
      await idle.waitForURL('**/login?redirect=**', { timeout: 75000 })
      assert.equal(await idle.evaluate(() => localStorage.getItem('token')), null)
      const expired = await short.request.get(shortApi + '/api/v1/auth/me', { headers: { Authorization: 'Bearer ' + signed } })
      assert.equal(expired.status(), 401)
      pass('real signed JWT expires while idle; UI logs out and backend returns 401')
      await short.close()
    }
    console.log('Browser acceptance checks:', checks)
  } finally {
    for (const item of created) {
      const cleanup = await browser.newContext()
      const result = await cleanup.request.delete(apiBase + '/api/v1/agent/inspection/conversations/' + item.id,
        { headers: item.headers })
      console.log('Dedicated browser conversation cleanup:', result.status())
      await cleanup.close()
    }
    await browser.close()
  }
}
main().catch(error => { console.error('Browser acceptance incomplete:', error.name, error.message.replace(/Bearer\s+\S+/g, 'Bearer [redacted]')); process.exitCode = 1 })
