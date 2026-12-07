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

test('Escape that closes something in the map is marked handled, so an enclosing dialog stays open', () => {
  const s = src('components/workspace/WorldFlowMap.vue')
  assert.match(s, /aria-label="Selected person" @keydown\.esc\.stop\.prevent="closeCard"/)
  assert.match(s, /@keydown\.esc\.stop\.prevent="panelOpen = false"/)
  const onEscape = s.match(/function onEscape\(e\) \{[\s\S]*?\n\}/)[0]
  assert.match(onEscape, /closeCard\(\); handled\(e\)/)
  assert.match(onEscape, /panelOpen\.value = false; handled\(e\)/)
  assert.match(s, /function handled\(e\) \{ e\.preventDefault\(\); e\.stopPropagation\(\) \}/)
  assert.match(s, /function clearSearch\(e\) \{ if \(query\.value\) \{ query\.value = ''; handled\(e\) \} \}/)
  // focus goes back to where the person was chosen when that element is still there
  assert.match(s, /returnFocus = typeof document !== 'undefined' \? document\.activeElement : null/)
  assert.match(s, /back\?\.isConnected/)
})
