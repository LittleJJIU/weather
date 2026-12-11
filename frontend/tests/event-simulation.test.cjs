const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { createRequire } = require('node:module')
const { buildSync } = require('esbuild')
const req = createRequire(path.resolve(__dirname, '../package.json'))
const axios = req('axios')
const { testToken } = require('./inspection-server-fixture.cjs')
let storage, calls, handler, pinia, app, state, selected, requestedJob, revoked, blobs
global.window = { location: { pathname: '/simulation', search: '', hash: '', replace() {} }, addEventListener() {}, removeEventListener() {} }
global.localStorage = { getItem: key => storage.get(key) ?? null, setItem: (key,value) => storage.set(key,String(value)), removeItem: key => storage.delete(key) }
URL.createObjectURL = () => `blob:verified-${++blobs}`
URL.revokeObjectURL = value => revoked.push(value)
axios.defaults.adapter = config => { calls.push(config); return handler(config) }
const code = buildSync({ stdin: { contents: `export { createRenderer, h, ref, nextTick } from 'vue';
  export { createPinia, setActivePinia, disposePinia } from 'pinia';
  export { useAuthStore } from './src/store/auth';
  export { useSimulationStore } from './src/store/simulation';
  export { writeToken } from './src/utils/authSession';
  export { useEventSimulation } from './src/components/simulation/useEventSimulation';
  export { parseSimulationEventId, eventSimulationLocation, simulationMedia } from './src/api/eventSimulation';`,
  resolveDir: path.resolve(__dirname,'..'), loader: 'ts' }, bundle:true, packages:'external', platform:'node',format:'cjs',write:false }).outputFiles[0].text
const mod = { exports:{} }; new Function('require','module','exports',code)(req,mod,mod.exports)
const { createRenderer,h,ref,nextTick,createPinia,setActivePinia,disposePinia,useAuthStore,useSimulationStore,writeToken,useEventSimulation,parseSimulationEventId,eventSimulationLocation,simulationMedia } = mod.exports
const renderer = createRenderer({ createElement: type => ({ type,children:[] }), createText: text => ({ text }),createComment: text => ({text}),
  insert: (child,parent) => parent.children.push(child), remove() {}, setText() {}, setElementText() {},patchProp() {},parentNode() {},nextSibling() {} })
const response = (config,data) => ({ config,data,status:200,statusText:'OK',headers:{} })
const job = (status='completed') => ({ id:'a'.repeat(32),event_id:selected.value,algorithm_version:'traffic_geometry_v2',status,
  stage:status,progress:status==='completed'?100:10,message:status,cancel_requested:false,created_at:'',updated_at:'',
  views:status==='completed'?{oblique:'/api/v1/event-simulations/jobs/'+ 'a'.repeat(32)+'/video/oblique',overview:'/api/v1/event-simulations/jobs/'+ 'a'.repeat(32)+'/video/overview'}:{},target:null,warnings:[] })
async function tick() { for(let i=0;i<5;i++) { await nextTick(); await new Promise(resolve=>setImmediate(resolve)) } }
function mount(id=7,jobId=null) {
  selected = ref(id)
  requestedJob=ref(jobId)
  app = renderer.createApp({setup() { state=useEventSimulation(()=>selected.value,()=>requestedJob.value);return()=>h('div') }})
  app.use(pinia);app.mount({children:[]})
}
beforeEach(() => {
  storage=new Map([['token',testToken(1,Math.floor(Date.now()/1000)+3600)]]);calls=[];revoked=[];blobs=0;app=null
  pinia=createPinia();setActivePinia(pinia)
  handler=async config=>{
    if(config.url.includes('/source/')&&!config.url.endsWith('/video'))return response(config,{event_id:selected.value,ready:true,video_url:`/api/v1/event-simulations/source/${selected.value}/video`,title:'source'})
    if(config.url.endsWith('/jobs'))return response(config,job())
    if(config.url.endsWith('/cancel'))return response(config,job('cancelled'))
    if(config.url.endsWith('/playback'))return response(config,{schema_version:1,job_id:'a'.repeat(32),event_id:selected.value,times:[0,.1],vehicles:[]})
    if(config.responseType==='blob')return response(config,new Blob(['native video'],{type:'video/mp4'}))
    return response(config,job())
  }
})
afterEach(()=>{app?.unmount();disposePinia(pinia)})

test('bounded event identifiers and media allowlist exclude client-supplied paths',()=>{
  assert.equal(parseSimulationEventId('7'),7)
  for(const value of ['0','-1','2147483648','7.mp4',['7'],null,'1e2'])assert.equal(parseSimulationEventId(value),null)
  assert.deepEqual(eventSimulationLocation(7),{path:'/simulation',query:{mode:'reconstruction',eventId:'7'}})
  assert.throws(()=>simulationMedia('https://external.example/private'),/无效/)
})
test('event entry submits only event ID, authenticates media, and switches views without another job',async()=>{
  mount();await tick()
  assert.equal(state.job.value.status,'completed');assert.ok(state.sourceUrl.value);assert.ok(state.resultUrl.value)
  assert.equal(state.playback.value.event_id,7)
  const creation=calls.find(c=>c.url.endsWith('/jobs'))
  assert.deepEqual(JSON.parse(creation.data),{event_id:7,retry:false})
  assert.ok(calls.every(c=>c.headers.Authorization.startsWith('Bearer ')))
  await state.selectView('overview');assert.equal(state.view.value,'overview')
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,1)
})

test('an uploaded task opens its private source and replay without creating an event task',async()=>{
  const normal=handler,id='a'.repeat(32)
  handler=config=>config.url.endsWith(`/jobs/${id}/source`)
    ?Promise.resolve(response(config,{event_id:null,source_kind:'upload',title:'road.mp4',ready:true,video_url:`/api/v1/event-simulations/jobs/${id}/source/video`}))
    :config.url.endsWith(`/jobs/${id}`)?Promise.resolve(response(config,{...job(),event_id:null,source_kind:'upload',source_name:'road.mp4'})):normal(config)
  mount(null,id);await tick()
  assert.equal(state.job.value.source_kind,'upload')
  assert.equal(state.source.value.title,'road.mp4')
  assert.ok(state.sourceUrl.value);assert.ok(state.resultUrl.value)
  assert.equal(state.playback.value.event_id,null)
  assert.ok(!calls.some(c=>c.method==='post'))
  assert.ok(calls.some(c=>c.url===`/api/v1/event-simulations/jobs/${id}/source/video`))
})
test('late source response cannot overwrite another selected event',async()=>{
  const normal=handler;let release
  handler=config=>config.url.endsWith('/source/7')?new Promise(resolve=>{release=()=>resolve(response(config,{event_id:7,ready:true,video_url:'/api/v1/event-simulations/source/7/video'}))}):normal(config)
  mount();await tick();selected.value=8;await tick();release();await tick()
  assert.equal(state.source.value.event_id,8);assert.equal(state.job.value.event_id,8)
  assert.ok(!calls.some(c=>c.data&&JSON.parse(c.data).event_id===7))
})
test('logout clears and revokes private video URLs before stale responses are applied',async()=>{
  mount();await tick();assert.ok(state.resultUrl.value)
  await useAuthStore().logout({redirect:false});assert.equal(state.job.value,null);assert.equal(state.sourceUrl.value,'');assert.equal(state.resultUrl.value,'')
  assert.ok(revoked.length>=2)
  assert.equal(state.playback.value,null)
})

test('missing interactive artifacts preserve video playback and allow retry',async()=>{
  const normal=handler
  handler=config=>config.url.endsWith('/playback')?Promise.reject({response:{status:404}}):normal(config)
  mount();await tick()
  assert.equal(state.playback.value,null);assert.ok(state.playbackError.value);assert.ok(state.resultUrl.value)
  handler=normal;await state.loadPlayback();assert.equal(state.playback.value.event_id,7)
})

test('late interactive data cannot hydrate a different event',async()=>{
  const normal=handler;let release
  handler=config=>config.url.endsWith('/playback')&&selected.value===7?new Promise(resolve=>{release=()=>resolve(response(config,{schema_version:1,job_id:'a'.repeat(32),event_id:7,times:[0,.1],vehicles:[]}))}):normal(config)
  mount();await tick();selected.value=8;await tick();release();await tick()
  assert.equal(state.playback.value.event_id,8)
})
test('same-session token rotation preserves the task and loaded private videos',async()=>{
  const token=seconds=>'e30.'+Buffer.from(JSON.stringify({id:1,sid:'simulation-session',exp:Math.floor(Date.now()/1000)+seconds})).toString('base64url')+'.sig'
  writeToken(token(3600));mount();await tick()
  const current=state.job.value,source=state.sourceUrl.value,result=state.resultUrl.value,count=calls.length
  writeToken(token(7200));await tick()
  assert.equal(state.job.value,current);assert.equal(state.sourceUrl.value,source);assert.equal(state.resultUrl.value,result)
  assert.equal(calls.length,count);assert.equal(revoked.length,0)
})

test('cancellation acts on the existing task and does not create a replacement',async()=>{
  const normal=handler;handler=config=>config.url.endsWith('/jobs')?Promise.resolve(response(config,job('running'))):normal(config)
  mount();await tick();assert.equal(state.active.value,true)
  await state.cancel();assert.equal(state.job.value.status,'cancelled');assert.equal(state.active.value,false)
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,1)
})

test('returning to a completed event reads the existing task without submitting reconstruction again',async()=>{
  const normal=handler
  handler=config=>config.url.endsWith('/auth/me')?Promise.resolve(response(config,{id:1})):normal(config)
  await useAuthStore().fetchUserInfo()
  mount();await tick();assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,1)
  const first=state.job.value.id
  app.unmount();app=null
  assert.equal(useSimulationStore().jobFor(7),first)
  mount();await tick()
  assert.equal(state.job.value.id,first);assert.ok(state.resultUrl.value)
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,1)
  assert.ok(calls.some(c=>c.url.endsWith('/jobs/'+first)))
})

test('returning to a running task resumes polling and never replaces it on a temporary connection failure',async()=>{
  const normal=handler,id='a'.repeat(32)
  handler=config=>config.url.endsWith('/auth/me')?Promise.resolve(response(config,{id:1})):normal(config)
  await useAuthStore().fetchUserInfo()
  const workspace=useSimulationStore();workspace.rememberEvent(7);workspace.rememberJob(7,id)
  handler=config=>config.url.endsWith('/jobs/'+id)?Promise.resolve(response(config,job('running'))):normal(config)
  mount();await tick();assert.equal(state.active.value,true)
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,0)
  app.unmount();app=null
  handler=config=>config.url.endsWith('/jobs/'+id)?Promise.reject({response:{status:503}}):normal(config)
  mount();await tick();assert.ok(state.error.value);assert.equal(workspace.jobFor(7),id)
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,0)
})

test('a deleted saved task requires explicit reconnect before submitting a replacement',async()=>{
  const normal=handler,id='a'.repeat(32)
  handler=config=>config.url.endsWith('/auth/me')?Promise.resolve(response(config,{id:1})):normal(config)
  await useAuthStore().fetchUserInfo()
  const workspace=useSimulationStore();workspace.rememberEvent(7);workspace.rememberJob(7,id)
  handler=config=>config.url.endsWith('/jobs/'+id)?Promise.reject({response:{status:404}}):normal(config)
  mount();await tick()
  assert.ok(state.error.value);assert.equal(workspace.jobFor(7),null)
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,0)
  handler=normal;await state.load();await tick()
  assert.equal(state.job.value.status,'completed')
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,1)
})

test('history opens an exact completed task and switches versions without submission or original evidence',async()=>{
  const normal=handler,first='a'.repeat(32),second='b'.repeat(32)
  handler=config=>{
    if(config.url.endsWith('/source/7'))return Promise.reject({response:{status:404}})
    if(config.url.endsWith('/jobs/'+second))return Promise.resolve(response(config,{...job(),id:second}))
    if(config.url.endsWith('/jobs/'+second+'/playback'))return Promise.resolve(response(config,{schema_version:1,job_id:second,event_id:7,times:[0,.1],vehicles:[]}))
    return normal(config)
  }
  mount(7,first);await tick()
  assert.equal(state.job.value.id,first);assert.ok(state.resultUrl.value);assert.ok(state.sourceError.value)
  requestedJob.value=second;await tick()
  assert.equal(state.job.value.id,second);assert.equal(state.playback.value.job_id,second)
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,0)
})

test('status timeouts preserve the saved task and are not reported as a disconnected service',async()=>{
  const normal=handler,id='a'.repeat(32)
  handler=config=>config.url.endsWith('/auth/me')?Promise.resolve(response(config,{id:1})):normal(config)
  await useAuthStore().fetchUserInfo()
  useSimulationStore().rememberEvent(7)
  useSimulationStore().rememberJob(7,id)
  handler=config=>config.url.endsWith('/jobs/'+id)?Promise.reject({code:'ECONNABORTED'}):normal(config)
  mount();await tick()
  assert.match(state.error.value,/超时/)
  assert.equal(state.loading.value,false)
  assert.equal(useSimulationStore().jobFor(7),id)
  assert.equal(calls.filter(c=>c.url.endsWith('/jobs')).length,0)
  handler=normal;await state.load();await tick()
  assert.equal(state.job.value.id,id)
  assert.equal(state.error.value,'')
})
