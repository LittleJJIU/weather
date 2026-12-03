const {test}=require('node:test')
const assert=require('node:assert/strict')
const path=require('node:path')
const {buildSync}=require('esbuild')
const result=buildSync({entryPoints:[path.resolve(__dirname,'../src/components/tunnel/environment/trendChart.ts')],bundle:true,platform:'node',format:'cjs',write:false})
const mod={exports:{}};new Function('module','exports',result.outputFiles[0].text)(mod,mod.exports)
const {trendOptions}=mod.exports
test('environment curves retain zero values and zero limits, and never bridge missing periods',()=>{
 const time=Date.parse('2026-12-02T00:00:00Z')
 const options=trendOptions({sensor:{unit:'lx',lower_limit:0,upper_limit:100,stale_seconds:60},bucket_seconds:60,points:[
  {time:new Date(time).toISOString(),value:0},
  {time:new Date(time+60000).toISOString(),value:null},
  {time:new Date(time+600000).toISOString(),value:10},
 ]})
 assert.equal(options.series[0].data[0][1],0)
 assert.equal(options.series[0].data.length,4)
 assert.equal(options.series[0].data[1][1],null)
 assert.equal(options.series[0].data[2][1],null)
 assert.equal(options.series[0].connectNulls,false)
 assert.equal(options.series[0].markLine.data[0].yAxis,0)
 assert.equal(options.yAxis.min({min:5}),0)
 assert.equal(options.yAxis.max({max:12}),100)
})
