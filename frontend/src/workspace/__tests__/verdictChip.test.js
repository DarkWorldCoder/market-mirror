import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

// The audience views agree with each other and keep the reader in the chat: the Ask button, one answer chip, one
// segment palette, Escape that stays inside the map, and a 3D view that never picks a person on its own.
const src = (p) => readFileSync(fileURLToPath(new URL(`../../${p}`, import.meta.url)), 'utf8')
let server, load
test.before(async () => {
  server = await createServer({ configFile: false, plugins: [vue()], resolve: { alias: { '@': fileURLToPath(new URL('../..', import.meta.url)) } }, optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, hmr: false, watch: null } })
  load = async (p) => (await server.ssrLoadModule(p)).default ?? (await server.ssrLoadModule(p))
})
test.after(() => server?.close())

test('one answer chip everywhere: map colours and shapes, the map key words', async () => {
  const geo = await server.ssrLoadModule('/src/workspace/geoPlace.js')
  const Chip = await load('/src/components/workspace/VerdictChip.vue')
  for (const [raw, key] of [['Yes', 'yes'], ['maybe', 'maybe'], ['NO', 'no']]) {
    const html = await renderToString(createSSRApp(() => h(Chip, { verdict: raw })))
    assert.ok(html.includes(geo.VERDICT_LABELS[key]), `${raw} -> ${geo.VERDICT_LABELS[key]}`)
    assert.ok(html.includes(`--vc:${geo.VERDICT_COLORS[key]}`), `${raw} uses the map colour`)
    assert.ok(html.includes(geo.VERDICT_SHAPES[key]), `${raw} uses the map shape`)
  }
  assert.equal(await renderToString(createSSRApp(() => h(Chip, { verdict: 'unclear' }))), '<!---->')
  // no view keeps its own green, amber and red for answers
  for (const f of ['components/workspace/PersonPicker.vue', 'components/workspace/AudiencePersonCard.vue', 'components/workspace/WorldFlowMap.vue']) {
    const s = src(f)
    assert.doesNotMatch(s, /(pp-verdict|apc-verdict-chip|gm-verdict)\.(yes|maybe|no)/, `${f} colours answers itself`)
    assert.match(s, /VerdictChip/, `${f} uses VerdictChip`)
  }
})
