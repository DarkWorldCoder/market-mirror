import test from 'node:test'
import assert from 'node:assert/strict'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'

// The world map's states, rendered on the server: nobody to show, people with no place saved, the colour key and the feed.
let server, WorldFlowMap
test.before(async () => {
  server = await createServer({ configFile: false, plugins: [vue()], resolve: { alias: { '@': fileURLToPath(new URL('../..', import.meta.url)) } }, optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, hmr: false, watch: null } })
  WorldFlowMap = (await server.ssrLoadModule('/src/components/workspace/WorldFlowMap.vue')).default
})
test.after(() => server?.close())
const render = (props) => renderToString(createSSRApp(() => h(WorldFlowMap, props)))

test('a run with only accounts shows an empty state in place of the replay controls', async () => {
  const html = await render({ index: [{ agent_id: 1, kind: 'brand', name: 'Brand' }, { agent_id: 2, kind: 'community', name: 'Club' }] })
  assert.match(html, /Nobody to show on the map/)
  assert.doesNotMatch(html, /type="range"/)
  assert.doesNotMatch(html, /Show interactions/)
  assert.doesNotMatch(html, /class="rwm/)
})

test('people with no place saved are counted, and the colour key is a list', async () => {
  const index = [
    { agent_id: 1, name: 'Asha', segment: 'Students', country: 'India' },
    { agent_id: 2, name: 'Ben', segment: 'Parents', country: 'Kenya' },
    { agent_id: 3, name: 'Cy', segment: 'Parents' } // no city, no country
  ]
  const html = await render({ index })
  assert.match(html, /1<\/b> not on the map \(no place saved\)/)
  assert.match(html, /<ul class="wfm-legend" aria-label="Colour key"[^>]*><!--\[--><li/)
  assert.doesNotMatch(html, /<div class="wfm-legend/)
  assert.match(html, /Not on the map<\/b>/)
  // no recorded rounds: no slider, a plain line instead
  assert.match(html, /nothing to replay/)
  assert.doesNotMatch(html, /type="range"/)
})

test('the feed is a section with a heading, not a nested aside', async () => {
  const html = await render({ index: [{ agent_id: 1, name: 'Asha', segment: 'Students', country: 'India' }] })
  assert.doesNotMatch(html, /<aside/)
  assert.match(html, /<section class="wfm-feed" aria-labelledby="wfm-feed-title"/)
})

test('the feed says how many entries a step has and shows them 40 at a time', async () => {
  const index = [{ agent_id: 1, name: 'Asha', segment: 'Students', country: 'India' }]
  const entries = Array.from({ length: 95 }, (_, i) => ({ agent_id: 1, text: `Post ${i}`, kind: 'posted', source: 'social feed', context: 'twitter, round 1' }))
  const html = await render({ index, harvest: { entries } })
  assert.match(html, /<small[^>]*>40 of 95<\/small>/)
  assert.match(html, /Show 40 more/)
  assert.equal((html.match(/Post \d+/g) || []).length, 40)
})

test('nine segments share no colour: the ninth joins "Other segments" in the key', async () => {
  const index = Array.from({ length: 9 }, (_, i) => ({ agent_id: i + 1, name: `P${i}`, segment: `Seg ${i + 1}`, country: 'India' }))
  const html = await render({ index })
  assert.match(html, /Other segments \(2\)/)
  const keys = html.match(/<ul class="wfm-legend[\s\S]*?<\/ul>/)[0].match(/<li/g)
  assert.equal(keys.length, 8)
})
