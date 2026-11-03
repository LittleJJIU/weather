const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { buildSync } = require('esbuild')
const result = buildSync({ entryPoints: [path.resolve(__dirname, '../src/utils/frameOverlays.ts')],
  bundle: true, platform: 'node', format: 'cjs', write: false })
const mod = { exports: {} }
new Function('module', 'exports', result.outputFiles[0].text)(mod, mod.exports)
const { FrameOverlays, passesDetectionThreshold } = mod.exports

test('late image decode uses matching boxes and never the newest unrelated frame', () => {
  const frames = new FrameOverlays()
  frames.remember('A', { image: 'first', detections: [{ bbox: [0, 0, 10, 10] }] })
  frames.remember('A', { image: 'second', detections: [{ bbox: [20, 0, 30, 10] }] })
  assert.deepEqual(frames.get('A', 'first').detections[0].bbox, [0, 0, 10, 10])
  assert.deepEqual(frames.get('A', 'second').detections[0].bbox, [20, 0, 30, 10])
  assert.equal(frames.get('B', 'first'), undefined)
  assert.equal(frames.get('A', 'not-decoded'), undefined)
})

test('video history remains bounded and can be released', () => {
  const frames = new FrameOverlays()
  for (let index = 0; index < 100; index++) frames.remember('A', { image: String(index) })
  assert.equal(frames.get('A', '96'), undefined)
  assert.equal(frames.get('A', '97').image, '97')
  for (let index = 0; index < 20; index++) frames.remember(index, { image: 'frame' })
  assert.equal(frames.get('A', '99'), undefined)
  frames.clear()
  assert.equal(frames.get(19, 'frame'), undefined)
})

test('only backend-confirmed weak matches retain visible boxes below the creation threshold', () => {
  assert.equal(passesDetectionThreshold({}, .8, .25), true)
  assert.equal(passesDetectionThreshold({ track_id: 1 }, .18, .25), false)
  assert.equal(passesDetectionThreshold({ track_id: 1, tracking_only: true }, .18, .25), false)
  assert.equal(passesDetectionThreshold({ track_id: 1, tracking_only: true, tracking_confirmed: true }, .18, .25), true)
  assert.equal(passesDetectionThreshold({ track_id: 1, tracking_only: true, tracking_confirmed: true }, NaN, .25), false)
})
