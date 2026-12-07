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

test('the person picker searches only text the reader typed, and the 3D view never picks a person itself', () => {
  const picker = src('components/workspace/PersonPicker.vue')
  assert.match(picker, /@input="edited = true"/)
  assert.match(picker, /const query = computed\(\(\) => \(edited\.value \? term\.value\.trim\(\) : ''\)\)/)
  const scene = src('components/workspace/PersonaScene.vue')
  assert.doesNotMatch(scene, /matchingPeople|search\.value/)
  assert.doesNotMatch(scene, /selectedId\.value = (list|props\.people)\[0\]/)
})
