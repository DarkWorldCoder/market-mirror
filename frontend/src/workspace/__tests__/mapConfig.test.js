import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { DEFAULT_MAP_CONFIG, allowedBasemap, availableBasemaps } from '../mapConfig.js'
import * as mapConfig from '../mapConfig.js'

test('the default allows every map type', () => {
  assert.deepEqual(availableBasemaps(DEFAULT_MAP_CONFIG), ['auto', 'satellite', 'dark', 'simple'])
})

test('tiles off leaves only the offline map', () => {
  const off = { mode: 'off', streets: null, dark: null, satellite: null, glyphs: null }
  assert.deepEqual(availableBasemaps(off), ['simple'])
  assert.equal(allowedBasemap('satellite', off), 'simple')
})

test('a custom server without satellite drops that choice', () => {
  const custom = { mode: 'custom', streets: 'https://tiles.example.test/style.json', dark: 'https://tiles.example.test/style.json', satellite: null }
  assert.deepEqual(availableBasemaps(custom), ['auto', 'dark', 'simple'])
  assert.equal(allowedBasemap('satellite', custom), 'auto')
  assert.equal(allowedBasemap('dark', custom), 'dark')
})

test('satellite thumbnail: the page source has no hard-coded NASA host', () => {
  const vue = readFileSync(new URL('../../components/workspace/WorldFlowMap.vue', import.meta.url), 'utf8')
  assert.ok(!vue.includes('gibs.earthdata.nasa.gov'), 'satellite thumbnail still hard-codes the NASA host')
})

test('satellite thumbnail uses the configured host, not NASA', () => {
  const own = { ...DEFAULT_MAP_CONFIG, satellite: 'https://tiles.example.test/sat/{z}/{y}/{x}.jpeg' }
  assert.equal(mapConfig.satellitePreviewUrl(own), 'https://tiles.example.test/sat/2/1/2.jpeg')
  assert.equal(mapConfig.satellitePreviewUrl({ ...DEFAULT_MAP_CONFIG, satellite: null }), null)
  assert.equal(mapConfig.satellitePreviewUrl(DEFAULT_MAP_CONFIG), 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/GoogleMapsCompatible_Level8/2/1/2.jpeg')
})

test('satellite thumbnail: no request before the map config has loaded', () => {
  assert.equal(mapConfig.satellitePreviewUrl(null), null)
  assert.equal(mapConfig.satellitePreviewUrl(undefined), null)
})

test('satellite thumbnail: other placeholders are filled, not left in the URL', () => {
  const sub = { ...DEFAULT_MAP_CONFIG, satellite: 'https://{s}.tiles.example.test/sat/{z}/{x}/{-y}.jpeg' }
  assert.equal(mapConfig.satellitePreviewUrl(sub), 'https://a.tiles.example.test/sat/2/2/2.jpeg')
  const unknown = { ...DEFAULT_MAP_CONFIG, satellite: 'https://tiles.example.test/{q}/{z}/{y}/{x}.jpeg' }
  assert.equal(mapConfig.satellitePreviewUrl(unknown), null)
})

test('satellite thumbnail: a URL that would break the CSS is refused, not altered', () => {
  const bad = { ...DEFAULT_MAP_CONFIG, satellite: 'https://tiles.example.test/a"b\\c/{z}/{y}/{x}.jpeg' }
  assert.equal(mapConfig.satellitePreviewUrl(bad), null)
})
