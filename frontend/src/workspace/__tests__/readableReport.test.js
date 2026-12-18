import test from 'node:test'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

let server, ReadableReport
test.before(async () => {
  server = await createServer({
    configFile: false,
    plugins: [vue()],
    resolve: { alias: { '@': fileURLToPath(new URL('../..', import.meta.url)) } },
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, hmr: false, watch: null }
  })
  ReadableReport = (await server.ssrLoadModule('/src/components/workspace/ReadableReport.vue')).default
})
test.after(() => server?.close())

test('ReadableReport shows Not recorded with no bar for null values and 0% with a bar for real zeros (#656)', async () => {
  const report = {
    intro: 'Audience breakdown',
    cards: [],
    sections: [
      {
        type: 'bars',
        title: 'Would buy, by audience',
        unit: '%',
        rows: [
          { label: 'Active', value: 40, note: 'n=10' },
          { label: 'Zero', value: 0, note: 'n=5' },
          { label: 'Missing', value: null, note: 'n=3' }
        ]
      }
    ]
  }
  const html = await renderToString(createSSRApp(() => h(ReadableReport, { report })))
  const items = html.match(/<li[\s\S]*?<\/li>/g) || []
  assert.equal(items.length, 3)

  const [active, zero, missing] = items
  assert.match(active, /class="rr-bar"/)
  assert.match(active, /40%/)

  assert.match(zero, /class="rr-bar"/)
  assert.match(zero, /0%/)
  assert.doesNotMatch(zero, /Not recorded/)

  assert.doesNotMatch(missing, /class="rr-bar"/)
  assert.match(missing, /Not recorded/)
  assert.doesNotMatch(missing, /0%/)
})
