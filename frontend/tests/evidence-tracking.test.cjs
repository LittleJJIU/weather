const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { buildSync } = require('esbuild')
const result = buildSync({ entryPoints: [path.resolve(__dirname, '../src/utils/evidenceTracking.ts')],
  bundle: true, platform: 'node', format: 'cjs', write: false })
const mod = { exports: {} }
new Function('module', 'exports', result.outputFiles[0].text)(mod, mod.exports)
const { trackingIndex, targetFrameAt, containedVideoRect } = mod.exports

test('target lookup follows exact video frame and clears gaps after seeking', () => {
  const first = { frameIndex: 0, timestampSeconds: 0, bbox: [.1, .2, .4, .7], state: 'observed' }
  const missing = { frameIndex: 1, timestampSeconds: 1/30, bbox: null, state: 'missing' }
  const index = trackingIndex({ fps: 30, frames: [first, missing,
    { ...first, frameIndex: 2, bbox: [0, 0, NaN, 1] }] })
  assert.equal(targetFrameAt(index, 30, 0), first)
  assert.equal(targetFrameAt(index, 30, 1/30), missing)
  assert.equal(targetFrameAt(index, 30, 2/30), null)
  assert.equal(targetFrameAt(index, 30, 4), null)
  assert.equal(targetFrameAt(index, 30, -1), null)
  assert.equal(index.size, 2)
})

test('box coordinates respect letterboxing without cropping the source image', () => {
  assert.deepEqual(containedVideoRect(400, 300, 1920, 1080), { x: 0, y: 37.5, width: 400, height: 225 })
  assert.deepEqual(containedVideoRect(400, 300, 100, 200), { x: 125, y: 0, width: 150, height: 300 })
  assert.deepEqual(containedVideoRect(0, 300, 100, 200), { x: 0, y: 0, width: 0, height: 0 })
})
