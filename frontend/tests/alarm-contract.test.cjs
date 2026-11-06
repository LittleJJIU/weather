const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { buildSync } = require('esbuild')
const axios = require('axios')
const { TOKEN1 } = require('./inspection-server-fixture.cjs')
global.localStorage = { getItem: key => key === 'token' ? TOKEN1 : null }
const calls = []
axios.defaults.adapter = async config => {
  calls.push(config)
  return { data: config.url.endsWith('image') ? '文件已保存' : { code: 200, data: 'saved.mp4' },
    status: 200, statusText: 'OK', headers: {}, config }
}
const compiled = buildSync({ entryPoints: [path.resolve(__dirname, '../src/api/robotPatrol.ts')],
  bundle: true, platform: 'node', format: 'cjs', packages: 'external', write: false,
  define: { 'import.meta.env': '{}' } })
const mod = { exports: {} }
new Function('require','module','exports',compiled.outputFiles[0].text)(require,mod,mod.exports)
const api = mod.exports

test('only explicit text and distance fields are displayed', () => {
  assert.equal(api.formatAlarmLocation({ locationDesc: '巡检点B-桥面中央' }), '巡检点B-桥面中央')
  assert.equal(api.formatAlarmLocation({ distanceM: 12.5 }), '距巡检起点 12.5 米')
  assert.equal(api.formatAlarmLocation({ position: '12.5' }), '未知位置')
  assert.equal(api.formatAlarmLocation({ position: '巡检点B-桥面中央' }), '未知位置')
  assert.equal(api.formatAlarmWidth(3.2, 'px'), '3.2 px')
  assert.equal(api.formatAlarmWidth(3.2, null), '未知')
  assert.equal(api.formatAlarmWidth(null, 'px'), '未知')
})

test('video upload sends explicit average and distance without retired fields', async () => {
  const result = { blob: new Blob(['synthetic mp4']), filename: 'test.mp4', crack_pixels: 1,
    type: '危险裂缝', average_width: 2.5, min_width: 0.8, max_width: 4.6 }
  await api.saveRobotSegmentedVideo(result, { distanceM: 12.5, locationDesc: '巡检点B-桥面中央' })
  const data = calls.at(-1).data
  assert.equal(data.get('size'), null)
  assert.equal(data.get('position'), null)
  assert.equal(data.get('average_width'), '2.5')
  assert.equal(data.get('max_width'), '4.6')
  assert.equal(data.get('distance_m'), '12.5')
  assert.equal(data.get('location_desc'), '巡检点B-桥面中央')
  await api.saveRobotSegmentedVideo(result)
  assert.equal(calls.at(-1).data.get('distance_m'), null) // No inference from the legacy argument.
})

test('image sync sends min/max but never fabricates an average', async () => {
  const savedFetch = global.fetch
  global.fetch = async () => ({ ok: true, blob: async () => new Blob(['synthetic image']) })
  try {
    await api.saveRobotSegmentedImage({ crack_pixels: 1, type: '普通裂缝', max_width: 3.2,
      min_width: 0.8, segmented_image: 'data:image/png;base64,AA==' }, { locationDesc: '巡检点B-桥面中央' })
    const data = calls.at(-1).data
    assert.equal(data.get('size'), null)
    assert.equal(data.get('max_width'), '3.2')
    assert.equal(data.get('min_width'), '0.8')
    assert.equal(data.get('average_width'), null)
    assert.equal(data.get('distance_m'), null)
  } finally { global.fetch = savedFetch }
})
