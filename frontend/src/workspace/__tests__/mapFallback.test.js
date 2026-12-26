import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as mapConfig from '../mapConfig.js'

const { DEFAULT_MAP_CONFIG } = mapConfig
const base = 'https://app.example.test/workspace'

test('RealWorldMap no longer switches to offline on any error that mentions style', () => {
  const vue = readFileSync(new URL('../../components/workspace/RealWorldMap.vue', import.meta.url), 'utf8')
  const overview = readFileSync(new URL('../../components/workspace/overview/AudienceWorldMap.vue', import.meta.url), 'utf8')
  assert.doesNotMatch(vue, /openfreemap\|gibs\|openmaptiles\|style/i,
    'RealWorldMap.vue still switches the map to offline on any error that mentions "style"')
  assert.match(vue, /isTileFailure\(src, cfg, location\.href\)/)
  assert.match(vue, /isStyleResponseParseFailure\(e, pendingStyleUrl\)/)
  assert.match(vue, /style\.load', \(\) => \{ pendingStyleUrl = '';/)
  assert.doesNotMatch(vue, /!m\.isStyleLoaded\(\)/, 'style loading alone must not trigger offline fallback')
  assert.match(vue, /defineExpose\(\{[^}]*retryTiles/, 'the parent must be able to retry after an explicit basemap selection')
  assert.match(overview, /if \(unchanged\) mapRef\.value\?\.retryTiles\(\)/,
    'reselecting the current basemap after fallback must retry it')
})

test('an error that only mentions a style does not switch the map to offline', () => {
  assert.equal(mapConfig.isTileFailure('Style is not done loading', DEFAULT_MAP_CONFIG, base), false)
  assert.equal(mapConfig.isTileFailure('invalid style spec', DEFAULT_MAP_CONFIG, base), false)
})

test('a JSON parse error during an active remote style request triggers fallback', () => {
  const event = { error: new SyntaxError('Unexpected token in JSON at position 0') }
  assert.equal(mapConfig.isStyleResponseParseFailure(event, DEFAULT_MAP_CONFIG.streets, undefined), true)
})

test('a style-related message without an active style response does not trigger fallback', () => {
  const event = { error: new Error('Style is not done loading') }
  assert.equal(mapConfig.isStyleResponseParseFailure(event, DEFAULT_MAP_CONFIG.streets), false)
  assert.equal(mapConfig.isStyleResponseParseFailure(event, ''), false)
  const parseErrorWithSource = { sourceId: 'bm', error: new SyntaxError('Invalid JSON') }
  const parseErrorWithUrl = { error: Object.assign(new SyntaxError('Invalid JSON'), { url: DEFAULT_MAP_CONFIG.streets }) }
  assert.equal(mapConfig.isStyleResponseParseFailure(parseErrorWithSource, DEFAULT_MAP_CONFIG.streets), false)
  assert.equal(mapConfig.isStyleResponseParseFailure(parseErrorWithUrl, DEFAULT_MAP_CONFIG.streets), false)
})

test('sprite, icon and image URLs that are not tiles do not switch the map to offline', () => {
  assert.equal(mapConfig.isTileFailure('https://cdn.example.test/sprites/icon.png', DEFAULT_MAP_CONFIG, base), false)
  assert.equal(mapConfig.isTileFailure('https://cdn.example.test/img/photo.jpg', DEFAULT_MAP_CONFIG, base), false)
  assert.equal(mapConfig.isTileFailure('https://maps.example.test/sprites/sprite@2x.png', { streets: 'https://maps.example.test/style.json' }, base), false)
  assert.equal(mapConfig.isTileFailure('https://maps.example.test/images/marker.svg', { streets: 'https://maps.example.test/style.json' }, base), false)
  assert.equal(mapConfig.isTileFailure('https://maps.example.test/tiles/3/4/5.jpeg', { streets: 'https://maps.example.test/style.json' }, base), true)
})

test('a tile or style URL on a street host does switch the map to offline', () => {
  assert.equal(mapConfig.isTileFailure('https://tiles.openfreemap.org/styles/liberty', DEFAULT_MAP_CONFIG, base), true)
  assert.equal(mapConfig.isTileFailure('https://cdn.example.test/tiles/5/1/2', DEFAULT_MAP_CONFIG, base), true)
  assert.equal(mapConfig.isTileFailure('https://tiles.example.test/planet/5/1/2.pbf', { streets: 'https://tiles.example.test/style.json' }, base), true)
})

test('a basemap source ID does not mask a failed satellite tile URL', () => {
  const url = 'https://gibs.earthdata.nasa.gov/wmts/BlueMarble/7/64/32.jpeg'
  const event = { sourceId: 'bm', error: { url } }
  const src = mapConfig.tileErrorSource(event, { sources: { bm: { tiles: ['https://fallback.test/{z}/{x}/{y}'] } } })
  assert.equal(src, url)
  assert.equal(mapConfig.isTileFailure(src, DEFAULT_MAP_CONFIG, base), true)
})

test('basemap tile metadata identifies failures when MapLibre omits the request URL', () => {
  const event = { sourceId: 'bm', error: { message: 'Failed to load tile' } }
  const style = { sources: { bm: { tiles: [DEFAULT_MAP_CONFIG.satellite] } } }
  const src = mapConfig.tileErrorSource(event, style)
  assert.equal(src, DEFAULT_MAP_CONFIG.satellite)
  assert.equal(mapConfig.isTileFailure(src, DEFAULT_MAP_CONFIG, base), true)
})

test('a URL on the configured street host switches the map to offline, even without a tile-looking path', () => {
  const config = { streets: 'https://maps.example.test/v1/{z}/{x}/{y}' }
  assert.equal(mapConfig.isTileFailure('https://maps.example.test/v1/3/4/5', config, base), true)
  assert.equal(mapConfig.isTileFailure('https://other.example.test/v1/3/4/5', config, base), false)
})
