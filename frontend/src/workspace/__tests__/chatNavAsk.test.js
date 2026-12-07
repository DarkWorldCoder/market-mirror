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

const person = { agent_id: 7, name: 'Subhajit Mukherjee', segment: 'India young professionals', city: 'Siliguri', country: 'India' }
async function renderCard(props, nav) {
  const Card = await load('/src/components/workspace/AudiencePersonCard.vue')
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  const app = createSSRApp(() => h(Card, props))
  app.use(router)
  if (nav) app.provide('chatNav', nav)
  await router.push('/')
  return renderToString(app)
}

test('inside a chat the Ask control is a button that asks through chatNav, elsewhere a link', async () => {
  const nav = { askPerson() { return true } }
  const inChat = await renderCard({ person, run: 'market3000_mixed', askTo: { path: '/workspace/runs/market3000_mixed', query: { ask: '7' } } }, nav)
  assert.match(inChat, /<button[^>]*class="apc-ask"[^>]*>[\s\S]*?Ask Subhajit a question/)
  assert.doesNotMatch(inChat, /<a[^>]*class="apc-ask"/)
  const onPage = await renderCard({ person, run: 'market3000_mixed', askTo: { path: '/workspace/runs/market3000_mixed', query: { ask: '7' } } })
  assert.match(onPage, /<a[^>]*href="\/workspace\/runs\/market3000_mixed\?ask=7"[^>]*class="apc-ask"|<a[^>]*class="apc-ask"[^>]*href="\/workspace\/runs\/market3000_mixed\?ask=7"/)
})

test('the chat provides chatNav, and askPerson fills the composer through runCardAction', () => {
  const chat = src('components/workspace/ChatWorkspace.vue')
  assert.match(chat, /import \{ provideChatNav \} from '..\/..\/workspace\/chatNav\.js'/)
  assert.match(chat, /provideChatNav\(\{[\s\S]*?askPerson: \(run, person\) => runCardAction\(\{ type: 'ask', run, person \}\)/)
})

test('the chatNav navigator hands a usable person to the chat and refuses one without an id', async () => {
  const { chatNavigator } = await server.ssrLoadModule('/src/workspace/chatNav.js')
  const calls = []
  const nav = chatNavigator({ askPerson: (run, who) => calls.push([run, who]) })
  assert.equal(nav.askPerson('market3000_mixed', person), true)
  assert.deepEqual(calls, [['market3000_mixed', { id: '7', name: 'Subhajit Mukherjee', segment: 'India young professionals' }]])
  assert.equal(nav.askPerson('market3000_mixed', { name: 'No id' }), false)
})
