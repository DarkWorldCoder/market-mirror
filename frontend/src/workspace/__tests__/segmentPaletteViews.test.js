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

test('every audience view takes segment colours from the shared palette', () => {
  for (const f of ['components/workspace/BuyerResponses.vue', 'components/workspace/PeopleExplorer.vue', 'components/workspace/RunAudienceCard.vue', 'components/workspace/WorldFlowMap.vue', 'components/workspace/PersonaScene.vue']) {
    const s = src(f)
    assert.doesNotMatch(s, /SEGMENT_COLORS\[/, `${f} indexes SEGMENT_COLORS directly`)
    assert.match(s, /segmentPalette\(/, `${f} uses segmentPalette`)
  }
})
