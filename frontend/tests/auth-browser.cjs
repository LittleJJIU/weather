// Isolated real HTTPS + Chromium + Vue/Pinia + FastAPI/SQLAlchemy/JWT.
// No application accounts, databases or services are modified.
const { chromium } = require('playwright')
const { buildSync } = require('esbuild')
const { spawn, execFileSync } = require('node:child_process')
const fs = require('node:fs'), os = require('node:os'), path = require('node:path')
const assert = require('node:assert/strict'), net = require('node:net'), crypto = require('node:crypto')
const root = path.resolve(__dirname, '../..')
const tick = ms => new Promise(resolve => setTimeout(resolve, ms))
async function main() {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'weather-refresh-browser-'))
  const reserve = net.createServer(); await new Promise(resolve => reserve.listen(0, '127.0.0.1', resolve))
  const port = reserve.address().port; await new Promise(resolve => reserve.close(resolve))
  const origin = `https://localhost:${port}`, password = crypto.randomBytes(20).toString('hex')
  execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', folder+'/key.pem',
    '-out', folder+'/cert.pem', '-days', '1', '-subj', '/CN=localhost'], { stdio: 'ignore' })
  buildSync({ stdin: { contents: `import {createPinia,setActivePinia} from 'pinia';
    import {useAuthStore} from './src/store/auth'; import request from './src/utils/request';
    import {useInspectionAgentStore} from './src/store/agent/inspection';
    import {writeToken} from './src/utils/authSession';
    setActivePinia(createPinia()); window.app={auth:useAuthStore(),inspection:useInspectionAgentStore(),request,writeToken};`,
    resolveDir: path.join(root, 'frontend'), loader:'ts' }, bundle:true, platform:'browser', outfile:folder+'/bundle.js' })
  const log = fs.openSync(folder+'/backend.log','w')
  const backend = spawn(process.env.WEATHER_TEST_PYTHON || 'python', ['-m','uvicorn','refresh_browser_app:app',
    '--host','127.0.0.1','--port',String(port),'--ssl-keyfile',folder+'/key.pem','--ssl-certfile',folder+'/cert.pem'], {
    cwd:path.join(root,'backend/weather-api'), stdio:['ignore',log,log], env:{...process.env, PYTHONPATH:'.:tests',
      AUTH_COOKIE_SECURE:'true', AUTH_ALLOWED_ORIGINS:origin, REFRESH_BROWSER_TEST_DIR:folder, REFRESH_BROWSER_TEST_PASSWORD:password} })
  let context
  try {
    for (let i=0;i<100;i++) {
      if (backend.exitCode !== null) throw new Error('Fixture failed: '+fs.readFileSync(folder+'/backend.log','utf8'))
      try { await new Promise((resolve,reject) => { const s=net.connect(port,'127.0.0.1',()=>{s.end();resolve()});s.on('error',reject) }); break }
      catch { await tick(100) }
    }
    const launch = () => chromium.launchPersistentContext(folder+'/profile', { headless:true, ignoreHTTPSErrors:true })
    context = await launch(); let page = await context.newPage(); await page.goto(origin)
    await page.waitForFunction(()=>!!window.app)
    assert.equal(await page.evaluate(p=>app.auth.handleLogin({username:'a',password:p}),password),true)
    await page.evaluate(async()=>{await app.inspection.initialize();app.inspection.setDraft('第一条');await app.inspection.sendMessage()})
    const id = await page.evaluate(()=>app.inspection.currentId)
    assert.ok(id); assert.equal(await page.evaluate(()=>app.inspection.currentConversation.messages.length),2); console.log('PASS: login and real Inspection transcript')
    const cookie=(await context.cookies()).find(c=>c.name==='weather_refresh')
    assert.ok(cookie.httpOnly && cookie.secure && cookie.sameSite==='Strict' && cookie.expires>Date.now()/1000)
    assert.equal(await page.evaluate(()=>document.cookie.includes('weather_refresh')),false)
    console.log('PASS: persistent Secure/HttpOnly/SameSite cookie hidden from JavaScript')
    let refreshes=0; context.on('request',r=>{if(r.url().endsWith('/auth/refresh')) refreshes++})
    await page.evaluate(async()=>{
      const expired=await app.request.post('/test/expired-access')
      app.writeToken(expired.access_token)
      const requests=Array.from({length:6},()=>app.request.get('/api/v1/auth/me'))
      await Promise.all(requests)
    })
    assert.equal(refreshes,1)
    assert.equal(await page.evaluate(()=>app.inspection.currentId),id)
    await page.evaluate(async()=>{app.inspection.setDraft('续期后的消息');await app.inspection.sendMessage()})
    assert.equal(await page.evaluate(()=>app.inspection.currentConversation.messages.length),4)
    console.log('PASS: concurrent expiry single-flight and chat remains intact')
    await page.reload(); await page.waitForFunction(()=>!!window.app)
    assert.equal(await page.evaluate(()=>app.auth.ensureSession()),true)
    await page.evaluate(()=>app.inspection.initialize()); assert.equal(await page.evaluate(()=>app.inspection.currentId),id)
    console.log('PASS: reload restores server identity and durable SQL transcript repository')
    const second=await context.newPage();await second.goto(origin);await second.waitForFunction(()=>!!window.app)
    assert.equal(await second.evaluate(()=>app.auth.ensureSession()),true)
    const before=refreshes
    await page.evaluate(async()=>{const expired=await app.request.post('/test/expired-access');app.writeToken(expired.access_token)})
    await second.waitForFunction(()=>{try{return JSON.parse(atob(app.auth.token.split('.')[1])).exp*1000<Date.now()}catch{return false}})
    // Both tabs bootstrap concurrently using one cookie; Web Locks serialize rotation.
    await Promise.all([page.evaluate(()=>app.auth.ensureSession()),second.evaluate(()=>app.auth.ensureSession())])
    assert.ok(refreshes-before<=1);console.log('PASS: real multi-tab Web Locks prevent duplicate rotation')
    await second.close();await context.close();context=await launch();page=await context.newPage();await page.goto(origin)
    await page.waitForFunction(()=>!!window.app);assert.equal(await page.evaluate(()=>app.auth.ensureSession()),true)
    console.log('PASS: browser close/reopen restores persistent session')
    await page.evaluate(()=>app.auth.logout({redirect:false}))
    assert.equal(await page.evaluate(()=>app.auth.ensureSession()),false)
    assert.equal(await page.evaluate(p=>app.auth.handleLogin({username:'b',password:p}),password),true)
    await page.evaluate(()=>app.inspection.initialize())
    assert.equal(await page.evaluate(()=>app.inspection.conversations.length),0)
    console.log('PASS: logout revokes cookie; account B cannot see account A history')
  } finally {
    if(context)await context.close();backend.kill('SIGTERM');await new Promise(resolve=>backend.once('exit',resolve))
    fs.closeSync(log);fs.rmSync(folder,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
