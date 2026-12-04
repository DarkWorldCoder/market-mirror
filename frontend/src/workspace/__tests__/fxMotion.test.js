import test from 'node:test'
import assert from 'node:assert/strict'
import { beamPath, clamp, easeOutExpo, formatTicker, gaugeDash, mapDots, mapPoint, nextTypingState, percentOf, prefersReducedMotion, seeded, tickerValue } from '../../components/fx/motion.js'
import { DOTTED_MAP } from '../../components/fx/dottedMapData.js'

test('reduced motion follows the media query and fails safe', () => {
  const win = (matches) => ({ matchMedia: (q) => ({ matches, media: q }) })
  assert.equal(prefersReducedMotion(win(true)), true)
  assert.equal(prefersReducedMotion(win(false)), false)
  assert.equal(prefersReducedMotion({}), true, 'no matchMedia means no motion')
  assert.equal(prefersReducedMotion({ matchMedia: () => { throw new Error('blocked') } }), true)
  let asked = ''
  prefersReducedMotion({ matchMedia: (q) => { asked = q; return { matches: false } } })
  assert.equal(asked, '(prefers-reduced-motion: reduce)')
})

test('ticker eases from start to target and stops exactly on it', () => {
  assert.equal(easeOutExpo(0), 0)
  assert.equal(easeOutExpo(1), 1)
  assert.ok(easeOutExpo(0.5) > 0.9, 'most of the distance early')
  assert.equal(tickerValue(0, 120, 0, 1000), 0)
  assert.equal(tickerValue(0, 120, 1000, 1000), 120)
  assert.equal(tickerValue(0, 120, 5000, 1000), 120, 'clamped past the end')
  assert.equal(tickerValue(50, 10, 2000, 1000), 10, 'counts down too')
  assert.equal(tickerValue(0, 7, 10, 0), 7, 'zero duration jumps to the value')
  const mid = tickerValue(0, 100, 300, 1000)
  assert.ok(mid > 0 && mid < 100)
})

test('ticker formatting keeps a fixed number of decimals', () => {
  assert.equal(formatTicker(1234.5, { locale: 'en' }), '1,235')
  assert.equal(formatTicker(1234.5, { decimals: 1, locale: 'en' }), '1,234.5')
  assert.equal(formatTicker(3, { decimals: 1, locale: 'en' }), '3.0')
  assert.equal(formatTicker(42, { style: 'percent', locale: 'en' }), '42%')
  assert.equal(formatTicker(42.25, { style: 'percent', decimals: 1, locale: 'en' }), '42.3%')
  assert.equal(formatTicker(12.5, { style: 'currency', decimals: 2, locale: 'en', currency: 'USD' }), '$12.50')
  assert.equal(formatTicker(15300, { style: 'compact', locale: 'en' }), '15.3K')
  assert.equal(formatTicker(8, { prefix: '+', suffix: ' pts', locale: 'en' }), '+8 pts')
  assert.equal(formatTicker(1234, { locale: 'de' }), '1.234')
  assert.equal(formatTicker(null), '')
  assert.equal(formatTicker('nope'), '')
})

test('gauge maths clamps and fills the right share of the circle', () => {
  assert.equal(percentOf(50), 50)
  assert.equal(percentOf(3, 0, 4), 75)
  assert.equal(percentOf(140), 100)
  assert.equal(percentOf(-5), 0)
  assert.equal(percentOf(5, 10, 10), 0, 'empty range')
  assert.equal(percentOf(undefined), 0)
  const { circumference, dasharray } = gaugeDash(25)
  assert.ok(Math.abs(circumference - 2 * Math.PI * 45) < 1e-9)
  assert.equal(dasharray, `${(circumference / 4).toFixed(2)} ${circumference.toFixed(2)}`)
  assert.equal(gaugeDash(150).dasharray.split(' ')[0], circumference.toFixed(2))
  assert.equal(clamp(5, 0, 3), 3)
})

test('beam path runs centre to centre and bends by the curvature', () => {
  const box = { left: 100, top: 100, width: 400, height: 200 }
  const a = { left: 110, top: 180, width: 40, height: 40 }
  const b = { left: 450, top: 180, width: 40, height: 40 }
  assert.equal(beamPath(box, a, b).d, 'M 30,100 Q 200,100 370,100')
  assert.equal(beamPath(box, a, b, { curvature: 50 }).d, 'M 30,100 Q 200,50 370,100')
  assert.equal(beamPath(box, a, b).width, 400)
})

test('typing loop types, holds, deletes and moves to the next phrase', () => {
  let s = { index: 0, length: 0, deleting: false, hold: 0 }
  const phrases = ['ab', 'c']
  const seen = []
  for (let i = 0; i < 12; i++) { s = nextTypingState(phrases, s, 2); seen.push(s.text) }
  assert.deepEqual(seen.slice(0, 2), ['a', 'ab'])
  assert.ok(seen.includes('c'), 'reaches the second phrase')
  assert.equal(nextTypingState([], s).text, '')
  let one = { index: 0, length: 0, deleting: false, hold: 0 }
  for (let i = 0; i < 20; i++) one = nextTypingState(['hi'], one, 1)
  assert.equal(one.text, 'hi', 'a single phrase stays typed')
})

test('seeded random repeats and stays in range', () => {
  const a = seeded(7), b = seeded(7)
  const xs = Array.from({ length: 5 }, a)
  assert.deepEqual(xs, Array.from({ length: 5 }, b))
  assert.ok(xs.every(x => x >= 0 && x < 1))
})

test('dotted map data decodes to land dots inside the grid', () => {
  const dots = mapDots(DOTTED_MAP)
  assert.ok(dots.length > 1500 && dots.length < 6000, `dot count ${dots.length}`)
  assert.ok(dots.every(([x, y]) => x >= 0 && x < DOTTED_MAP.cols && y >= 0 && y < DOTTED_MAP.rows.length))
  const has = (lon, lat) => { const p = mapPoint(lon, lat, DOTTED_MAP); return dots.some(([x, y]) => Math.abs(x - p.x) <= 1 && Math.abs(y - p.y) <= 1) }
  assert.ok(has(-100, 40), 'United States is land')
  assert.ok(has(78, 22), 'India is land')
  assert.ok(has(20, 0), 'Central Africa is land')
  assert.ok(!has(-150, -30), 'South Pacific is sea')
  assert.ok(!has(-30, 30), 'mid Atlantic is sea')
  assert.deepEqual(mapPoint(DOTTED_MAP.lonMin, DOTTED_MAP.latMax, DOTTED_MAP), { x: 0, y: 0 })
})
