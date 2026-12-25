import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const { MAX_HEADS, HEADS_INTERVAL_MS, headFeatures, headsDue } = await import('../mapHeads.js')
const component = readFileSync(new URL('../../components/workspace/RealWorldMap.vue', import.meta.url), 'utf8')

const arc = (i, past = false) => ({ past, color: '#123456', path: Array.from({ length: 41 }, (_, p) => [i, p]) })

test('an all-rounds map with thousands of arcs animates at most MAX_HEADS heads', () => {
  const arcs = Array.from({ length: 2000 }, (_, i) => arc(i))
  const heads = headFeatures(arcs, 1000)
  assert.equal(heads.length, MAX_HEADS)
  assert.equal(heads.length, 200)
})

test('a single round with a few arcs still shows one moving head per arc', () => {
  const arcs = [arc(0), arc(1), arc(2, true)]
  const heads = headFeatures(arcs, 0)
  assert.equal(heads.length, 2)
  assert.deepEqual(heads[0].geometry.type, 'Point')
  assert.equal(heads[0].properties.color, '#123456')
})

test('heads move as time passes', () => {
  const arcs = [arc(0)]
  const a = headFeatures(arcs, 0)[0].geometry.coordinates
  const b = headFeatures(arcs, 1200)[0].geometry.coordinates
  assert.notDeepEqual(a, b)
})

test('heads are rebuilt on a slower timer, not on every frame', () => {
  assert.equal(headsDue(-Infinity, 16), true)
  assert.equal(headsDue(1000, 1000 + HEADS_INTERVAL_MS - 1), false)
  assert.equal(headsDue(1000, 1000 + HEADS_INTERVAL_MS), true)
})

test('RealWorldMap.vue animates heads through the throttled helper', () => {
  assert.match(component, /headsDue\(headsAt, t\)/, 'animate() must gate the mm-heads update with headsDue')
  assert.doesNotMatch(component, /arcPaths\.filter\(\(a\) => !a\.past\)\.map/, 'animate() must not rebuild one head per arc every frame')
})
