const { test } = require('node:test')
const assert = require('node:assert/strict')
const path = require('node:path')
const { buildSync } = require('esbuild')
const code = buildSync({ entryPoints: [path.resolve(__dirname, '../src/components/simulation/replay/kinematics.ts')],
  bundle: true, platform: 'node', format: 'cjs', write: false }).outputFiles[0].text
const mod = { exports: {} }; new Function('module', 'exports', code)(mod, mod.exports)
const { poseAt, distances, traveledDistance } = mod.exports
const vehicle = (samples = [[0, 0, 0, 3], [1, 0, 0, 5], null, [20, 0, 0, 0]]) => ({ id: '1',
  dimensions_m: { length: 4, width: 2, height: 1.5 }, samples })
const pose = (x, y, heading = 0) => ({ vehicle: vehicle(), x, y, heading, speed: 0 })
const close = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-6, `${actual} != ${expected}`)

test('interpolates ground position and speed while taking the shortest heading arc', () => {
  const p = poseAt(vehicle([[0,0,Math.PI-.1,3],[1,0,-Math.PI+.1,5]]), [0,.1], .05)
  close(p.x, .5); close(p.speed, 4); close(p.heading, Math.PI)
})
test('missing states and clip bounds never become interpolated vehicle evidence', () => {
  const v = vehicle(), times = [0,.1,.2,.3]
  assert.equal(poseAt(v,times,.25), null)
  assert.equal(poseAt(v,times,-1), null); assert.equal(poseAt(v,times,1), null)
  assert.equal(poseAt(v,times,.15).x, 1)
  assert.equal(poseAt(v,times,.3).x, 20)
  close(traveledDistance(v,times,.3),1)
})
test('net clearance uses oriented body footprints, distinct from center distance', () => {
  let d = distances(pose(0,0),pose(10,0)); close(d.center,10); close(d.clearance,6)
  d = distances(pose(0,0),pose(0,5)); close(d.clearance,3)
  d = distances(pose(0,0),pose(5,0,Math.PI/2)); close(d.clearance,2)
  d = distances(pose(0,0),pose(6,4)); close(d.clearance,Math.sqrt(8))
})
test('intersecting or touching estimated envelopes have zero clearance without claiming collision', () => {
  const d = distances(pose(0,0),pose(1,0,Math.PI/3))
  assert.equal(d.overlapping,true); assert.equal(d.clearance,0)
  assert.equal(distances(pose(0,0),pose(4,0)).clearance,0)
})
test('partially elapsed observation contributes proportional distance; long gaps do not', () => {
  close(traveledDistance(vehicle(),[0,.1,.2,.3],.05),.5)
  close(traveledDistance(vehicle([[0,0,0,0],[10,0,0,0]]),[0,1],1),0)
})
