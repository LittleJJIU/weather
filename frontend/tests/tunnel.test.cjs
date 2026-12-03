const {test}=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const {buildSync}=require('esbuild')
function compile(name,replace){
  const source=fs.readFileSync(path.resolve(__dirname,`../src/components/tunnel/${name}.ts`),'utf8')
  const code=buildSync({stdin:{contents:replace?replace(source):source,resolveDir:path.resolve(__dirname,'../src/components/tunnel'),loader:'ts'},bundle:true,platform:'node',format:'cjs',write:false}).outputFiles[0].text
  const mod={exports:{}};new Function('module','exports',code)(mod,mod.exports);return mod.exports
}
const {validPolygon,defaultSettings,defaultRules}=compile('types')

test('source configuration defaults are independent and invalid regions are rejected',()=>{
  const settings=defaultSettings();settings.variant='difficult';settings.confidence=.85
  const rules=defaultRules();rules.helmet=false
  assert.equal(defaultSettings().variant,'easy');assert.equal(defaultRules().helmet,true)
  assert.equal(defaultSettings().confidence,.25)
  const rectangle=[{x:.1,y:.1},{x:.8,y:.1},{x:.8,y:.8},{x:.1,y:.8}]
  assert.equal(validPolygon(rectangle),true)
  assert.equal(validPolygon([rectangle[0],rectangle[2],rectangle[1],rectangle[3]]),false)
  assert.equal(validPolygon([{x:0,y:0},{x:Infinity,y:0},{x:1,y:1}]),false)
})

