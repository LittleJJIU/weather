// Short, isolated UI check. All API calls are fixtures; no model or business DB.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

async function main() {
  if (!process.argv.includes('--run')) { console.log('Start Vite, then use --run. Optional EVENT_REPLAY_FIXTURE and EVENT_REPLAY_VIDEO point to local test artifacts.'); return }
  const origin = process.env.EVENT_REPLAY_ORIGIN || 'http://127.0.0.1:5177'
  const output = path.resolve(__dirname, '../../.runtime/browser-check/event-reconstruction')
  fs.mkdirSync(output, { recursive: true })
  const id = 'a'.repeat(32), olderId = 'b'.repeat(32), times = Array.from({ length: 101 }, (_, i) => i / 10)
  const data = process.env.EVENT_REPLAY_FIXTURE ? JSON.parse(fs.readFileSync(process.env.EVENT_REPLAY_FIXTURE, 'utf8')) : {
    schema_version: 1, job_id: id, event_id: 7, times, duration_seconds: 10,
    bounds_m: [[-20, -20], [30, 30]], road: { surfaces: [[-15,-12,25,18]], context: [] },
    estimation: { metric_validated: false }, vehicles: [0,1,2].map(i => ({id:String(i+1),class_name:'car',
      dimensions_m:{length:4.5,width:1.8,height:1.5},is_event_target:i===0,
      samples:times.map(t=>[t*2-8, i*5-8, 0, 2])})) }
  data.job_id = id; data.event_id = 7
  const video = process.env.EVENT_REPLAY_VIDEO ? fs.readFileSync(process.env.EVENT_REPLAY_VIDEO) : Buffer.alloc(0)
  const token = 'e30.'+Buffer.from(JSON.stringify({id:1,sid:'browser-fixture',iat:Math.floor(Date.now()/1000),exp:Math.floor(Date.now()/1000)+3600})).toString('base64url')+'.test'
  const browser = await chromium.launch({ headless:true, channel:'msedge', args:['--enable-unsafe-swiftshader'] })
  const errors = [], requests = []
  let jobState = 'completed', submissions = 0
  const deletedIds = new Set()
  let deleteCalls = 0, cancelCalls = 0
  try {
    const context = await browser.newContext({ viewport:{width:1440,height:1000} })
    await context.addInitScript(token => {
      localStorage.setItem('token', token)
      window.WebSocket = class { static OPEN=1;readyState=1;send(){};close(){} }
    },token)
    await context.route('**/api/v1/**', route => {
      const request=route.request(), url=new URL(request.url()).pathname
      requests.push(url)
      const json=value=>route.fulfill({contentType:'application/json',body:JSON.stringify(value)})
      if(url.endsWith('/auth/refresh'))return json({access_token:token})
      if(url.endsWith('/auth/me'))return json({id:1,username:'UI test',role:'admin'})
      if(request.method()==='DELETE' && /\/event-simulations\/jobs\/[ab]{32}$/.test(url)) {
        deletedIds.add(url.split('/').pop());deleteCalls++
        return route.fulfill({status:204})
      }
      if(url.endsWith('/jobs/'+id+'/cancel')) {
        jobState='cancelled';cancelCalls++
        return json({id,event_id:7,status:'cancelled'})
      }
      if(url.endsWith('/event-simulations/jobs') && request.method()==='GET') {
        const params=new URL(request.url()).searchParams
        const rows=submissions ? [{id,event_id:7,title:'逆行事件',device_id:'交通摄像头 01',status:jobState,progress:100,created_at:'2026-11-24T10:00:00',updated_at:'2026-11-24T10:00:00'},
          {id:olderId,event_id:8,title:'拥堵事件',device_id:'交通摄像头 02',status:'completed',progress:100,created_at:'2026-11-23T09:00:00',updated_at:'2026-11-23T09:00:00'}] : []
        const filtered=rows.filter(row=>!deletedIds.has(row.id) && (!params.get('event_id') || String(row.event_id)===params.get('event_id')) && (!params.get('status') || row.status===params.get('status')))
        return json({items:filtered,total:filtered.length,offset:0,limit:10,has_more:false})
      }
      if(url==='/api/v1/events/')return json({items:[{id:7,title:'逆行',type:'danger',status:'pending',timestamp:'2026-11-04T15:27:00',device_id:'dev_5eb88838',video_path:'/api/v1/event-simulations/source/7/video',meta_data:{stats:{avg_speed:2}}}]})
      if(url.endsWith('/source/7'))return json({event_id:7,title:'逆行事件',timestamp:'2026-11-16T10:26:58',device_id:'交通摄像头 01',ready:true,video_url:'/api/v1/event-simulations/source/7/video',trigger_seconds:5,source_target_id:'42'})
      if(url.endsWith('/source/8'))return json({event_id:8,title:'拥堵事件',timestamp:'2026-11-23T09:00:00',device_id:'交通摄像头 02',ready:true,video_url:'/api/v1/event-simulations/source/8/video',trigger_seconds:5,source_target_id:null})
      if(url.endsWith('/video')||/\/video\/(oblique|overview|follow)$/.test(url))return route.fulfill({contentType:'video/mp4',body:video})
      if(url.endsWith('/playback'))return json(url.includes(olderId)?{...data,job_id:olderId,event_id:8}:data)
      if(url.endsWith('/events/7/tracking'))return json({eventId:7,available:true,mode:'tracked',fps:30,frames:Array.from({length:300},(_,i)=>({frameIndex:i,timestampSeconds:i/30,bbox:[.4,.5,.5,.7],state:'observed'})),note:'黄色框用于提示待核对车辆。'})
      if(url.endsWith('/event-simulations/jobs') || url.endsWith('/event-simulations/jobs/'+id)) {
        if(request.method()==='POST')submissions++
        return json({id,event_id:7,status:jobState,progress:jobState==='completed'?100:30,message:jobState==='completed'?'事件三维重建已完成':'正在估计道路平面与相机几何',views:jobState==='completed'?{oblique:`/api/v1/event-simulations/jobs/${id}/video/oblique`,overview:`/api/v1/event-simulations/jobs/${id}/video/overview`,follow:`/api/v1/event-simulations/jobs/${id}/video/follow`}:{},target:{status:'matched',vehicle_ids:[data.vehicles[0].id]},warnings:[],algorithm_version:'traffic_geometry_v2'})
      }
      if(url.endsWith('/event-simulations/jobs/'+olderId))return json({id:olderId,event_id:8,status:'completed',progress:100,message:'事件三维重建已完成',views:{oblique:`/api/v1/event-simulations/jobs/${olderId}/video/oblique`},target:null,warnings:[],algorithm_version:'traffic_geometry_v2'})
      return json([])
    })
    let page = await context.newPage()
    page.on('pageerror',error=>errors.push(error.message))
    await page.goto(`${origin}/simulation?mode=reconstruction`)
    await page.getByText('从一个真实事件开始',{exact:true}).waitFor()
    await page.goto(`${origin}/simulation?mode=reconstruction&eventId=7`)
    await page.locator('.canvas-host canvas').waitFor({timeout:30000})
    assert.equal(await page.getByText('重建信息与估计说明',{exact:true}).count(),0)
    assert.equal(await page.locator('.measurement-note').count(),0)
    await page.locator('.speed-value strong').filter({hasText:/[0-9]/}).waitFor()
    assert.equal(await page.locator('.webgl-error').count(),0)
    await page.getByRole('button',{name:'全屏对照',exact:true}).click()
    assert.equal(await page.evaluate(()=>document.fullscreenElement?.classList.contains('event-reconstruction')),true)
    await page.getByRole('button',{name:'全屏对照',exact:true}).click()
    const initial=await page.locator('.canvas-host canvas').screenshot()
    await page.getByRole('button',{name:'俯视',exact:true}).click()
    await page.waitForTimeout(300)
    const overhead=await page.locator('.canvas-host canvas').screenshot()
    assert.notDeepEqual(initial,overhead,'camera preset changes actual rendered pixels')
    await page.getByRole('button',{name:'斜视',exact:true}).click()
    const canvas=page.locator('.canvas-host canvas'), bounds=await canvas.boundingBox()
    await page.mouse.move(bounds.x+bounds.width*.5,bounds.y+bounds.height*.5)
    await page.mouse.down();await page.mouse.move(bounds.x+bounds.width*.65,bounds.y+bounds.height*.58,{steps:12});await page.mouse.up()
    await page.getByRole('button',{name:'播放回放',exact:true}).click()
    await page.waitForTimeout(650)
    await page.getByRole('button',{name:'暂停回放',exact:true}).click()
    assert.ok(Number(await page.getByRole('slider',{name:'事件回放时间'}).inputValue())>.1)
    await page.getByRole('button',{name:'定位触发时刻',exact:true}).click()
    assert.equal(Number(await page.getByRole('slider',{name:'事件回放时间'}).inputValue()),5)
    if(video.length) {
      const sourceTime=await page.locator('.evidence-stage video').evaluate(el=>el.currentTime)
      assert.ok(Math.abs(sourceTime-5)<.1,'source and scene share the timeline')
    }
    const index=data.times.findLastIndex(t=>t<=5), present=data.vehicles.filter(v=>v.samples[index])
    await page.locator('#analysis-vehicle').selectOption(present[0].id)
    await page.getByRole('button',{name:'车辆间距',exact:true}).click()
    await page.locator('#comparison-vehicle').selectOption(present[1].id)
    assert.match(await page.locator('.distance-grid').innerText(),/[0-9]/)
    await page.screenshot({path:path.join(output,'distances.png'),fullPage:true})
    await page.getByRole('button',{name:'速度与轨迹',exact:true}).click()
    await page.screenshot({path:path.join(output,'desktop.png'),fullPage:true})
    await page.getByRole('button',{name:'导出视频',exact:true}).click()
    await page.getByRole('button',{name:'全场俯视',exact:true}).click()
    assert.ok(requests.some(url=>url.endsWith('/video/overview')))
    assert.equal(Number(await page.getByRole('slider',{name:'事件回放时间'}).inputValue()),5)
    await page.getByRole('button',{name:'自由视角',exact:true}).click()
    await page.locator('.canvas-host canvas').waitFor()
    await page.setViewportSize({width:820,height:1000})
    await page.screenshot({path:path.join(output,'tablet.png'),fullPage:true})
    await page.setViewportSize({width:390,height:844})
    await page.screenshot({path:path.join(output,'mobile.png'),fullPage:true})
    const overflow=await page.locator('.event-reconstruction').evaluate(el=>el.scrollWidth>el.clientWidth+1)
    assert.equal(overflow,false,'reconstruction layout has no horizontal overflow')
    await page.setViewportSize({width:1440,height:1000})
    async function leave() {
      await page.getByRole('link',{name:'智能监控',exact:true}).click()
      await page.waitForURL(url=>url.pathname==='/')
    }
    async function returnToFactory() {
      await page.getByRole('link',{name:'仿真工厂',exact:true}).click()
      await page.waitForURL(url=>url.pathname==='/simulation' && url.searchParams.get('eventId')==='7' && url.searchParams.get('mode')==='reconstruction')
    }
    await leave();await returnToFactory()
    await page.locator('.canvas-host canvas').waitFor()
    assert.equal(submissions,1,'returning to a completed event does not submit a new reconstruction')
    await page.reload();await page.locator('.canvas-host canvas').waitFor()
    assert.equal(submissions,1,'reload restores the stored task identity')
    jobState='running'
    await leave();await returnToFactory()
    await page.locator('.status-badge.running').waitFor()
    await leave();jobState='completed';await returnToFactory()
    await page.locator('.canvas-host canvas').waitFor()
    assert.equal(submissions,1,'a background-completed task remains the same task')
    await page.goto(`${origin}/simulation?mode=reconstruction`)
    await page.locator('.canvas-host canvas').waitFor()
    assert.equal(new URL(page.url()).searchParams.get('eventId'),'7')
    await page.getByRole('button',{name:'重建记录',exact:true}).click()
    await page.locator('.history-item').filter({hasText:'#8 · 拥堵事件'}).waitFor()
    await page.screenshot({path:path.join(output,'history-desktop.png'),fullPage:true})
    await page.getByRole('combobox',{name:'筛选重建状态'}).selectOption('completed')
    await page.locator('.history-item').filter({hasText:'#8 · 拥堵事件'}).click()
    await page.waitForURL(url=>url.searchParams.get('eventId')==='8' && url.searchParams.get('jobId')===olderId)
    await page.locator('.canvas-host canvas').waitFor()
    assert.equal(submissions,1,'history selection is read-only')
    await page.close()
    page=await context.newPage()
    page.on('pageerror',error=>errors.push(error.message))
    await page.goto(`${origin}/simulation`)
    await page.waitForURL(url=>url.searchParams.get('eventId')==='8' && url.searchParams.get('jobId')===olderId)
    await page.locator('.canvas-host canvas').waitFor()
    assert.equal(submissions,1,'a new browser tab restores the persisted selected result')
    await page.evaluate(()=>{localStorage.removeItem('weather:simulation:v1:user:1');sessionStorage.clear()})
    await page.goto(`${origin}/simulation?mode=reconstruction`)
    await page.waitForURL(url=>url.searchParams.get('jobId')===id)
    await page.locator('.canvas-host canvas').waitFor()
    assert.equal(submissions,1,'server history restores the latest result when browser selection is absent')
    await leave()
    await page.locator('.event-card').first().click()
    const modal=page.getByRole('dialog',{name:'逆行',exact:true})
    await modal.waitFor()
    const targetToggle=modal.getByRole('button',{name:'隐藏目标框',exact:true})
    await targetToggle.waitFor()
    assert.equal(await modal.getByText(/黄色框|该时刻无可靠定位/).count(),0)
    await targetToggle.click()
    await modal.getByRole('button',{name:'显示目标框',exact:true}).click()
    const review=await modal.getByRole('button',{name:'智能复核',exact:true}).boundingBox()
    const simulation=await modal.getByRole('button',{name:'3D仿真',exact:true}).boundingBox()
    assert.ok(Math.abs(review.y-simulation.y)<2,'event actions share one row')
    await page.screenshot({path:path.join(output,'event-detail-desktop.png'),fullPage:true})
    await page.setViewportSize({width:390,height:844})
    const modalOverflow=await modal.evaluate(el=>el.scrollWidth>el.clientWidth+1)
    assert.equal(modalOverflow,false)
    await page.screenshot({path:path.join(output,'event-detail-mobile.png'),fullPage:true})
    await modal.getByRole('button',{name:'关闭事件详情',exact:true}).click()
    await page.setViewportSize({width:1440,height:1000})
    await returnToFactory();await page.locator('.canvas-host canvas').waitFor()
    const historyButton=page.getByRole('button',{name:'重建记录',exact:true})
    const historyBounds=await historyButton.boundingBox(), badgeBounds=await page.locator('.status-badge').boundingBox()
    assert.ok(historyBounds.x<badgeBounds.x,'history appears to the left of completion status')
    await historyButton.click()
    await page.getByRole('button',{name:'删除事件 #8 的重建记录',exact:true}).waitFor()
    page.once('dialog',dialog=>dialog.accept())
    await page.getByRole('button',{name:'删除事件 #8 的重建记录',exact:true}).click()
    await page.waitForFunction(()=>!document.querySelector('.history-row')?.textContent.includes('清理中…'))
    await page.getByRole('button',{name:'删除事件 #8 的重建记录',exact:true}).waitFor({state:'detached'})
    assert.equal(new URL(page.url()).searchParams.get('eventId'),'7')
    page.once('dialog',dialog=>dialog.dismiss())
    await page.getByRole('button',{name:'删除事件 #7 的重建记录',exact:true}).click()
    assert.equal(deleteCalls,1,'dismissing confirmation does not delete')
    jobState='running'
    await historyButton.click();await historyButton.click()
    await page.locator('.history-status.running').waitFor()
    page.once('dialog',dialog=>dialog.accept())
    await page.getByRole('button',{name:'删除事件 #7 的重建记录',exact:true}).click()
    await page.getByText('从一个真实事件开始',{exact:true}).waitFor()
    assert.equal(deleteCalls,2);assert.equal(cancelCalls,1)
    assert.equal(new URL(page.url()).searchParams.get('eventId'),null)
    await page.reload();await page.getByText('从一个真实事件开始',{exact:true}).waitFor()
    assert.equal(submissions,1,'deleting the current result never starts another reconstruction')
    assert.deepEqual(errors,[])
    await context.close()
    console.log('UI: WebGL, playback, source sync, comparison, responsive layout, top navigation return, reload, background completion without duplicate submission: passed')
    console.log('Screenshots:',output)
  } finally { await browser.close() }
}
main().catch(error=>{console.error(error);process.exitCode=1})
