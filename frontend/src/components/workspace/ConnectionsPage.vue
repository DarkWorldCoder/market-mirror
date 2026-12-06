<template>
  <div class="mm-conn-page">
    <div class="ws-catalog-head">
      <div><h1>Connections</h1><p class="ws-note">Bring your data and tools into MarketMirror, and use MarketMirror from your other AI apps.</p></div>
    </div>
    <div v-if="summaryState === 'loading'" class="cp-summary-skeleton" role="status" aria-live="polite">
      <span class="ws-sr-only">Loading connection status</span>
      <i v-for="n in 3" :key="n" aria-hidden="true"></i>
    </div>
    <div v-else-if="summaryState === 'error'" class="cp-summary-error" role="alert">
      <CircleAlert :size="16" aria-hidden="true" />
      <span>Could not load the connection status. Check that MarketMirror is running.</span>
      <Button variant="outline" size="sm" @click="loadSummary">Try again</Button>
    </div>
    <ul v-else class="mm-conn-summary" aria-label="Connection summary">
      <template v-if="loadedParts.connectors">
        <li><span><Plug :size="15" aria-hidden="true" /><b>{{ summary.connected }}</b> of {{ summary.servers }} MCP {{ summary.servers === 1 ? 'server' : 'servers' }} connected<template v-if="summary.failing">, {{ summary.failing }} need attention</template></span></li>
        <li><span><Wrench :size="15" aria-hidden="true" /><b>{{ summary.toolsOn }}</b> {{ summary.toolsOn === 1 ? 'tool' : 'tools' }} on in chat</span></li>
      </template>
      <li v-else><span><CircleAlert :size="15" aria-hidden="true" />Could not check MCP servers</span></li>
      <li><button type="button" @click="settingsOpen = true"><Cpu :size="15" aria-hidden="true" /><template v-if="loadedParts.models"><b>{{ summary.modelsReady }}</b> {{ summary.modelsReady === 1 ? 'model' : 'models' }} ready</template><template v-else>Models not checked</template><span class="cp-summary-link">Model settings<ChevronRight :size="14" aria-hidden="true" /></span></button></li>
    </ul>
    <TabsRoot :model-value="tab" activation-mode="automatic" @update:model-value="select">
      <TabsList class="cp-tabs" aria-label="Connection type">
        <TabsTrigger v-for="t in tabs" :id="`${uid}-${t.id}`" :key="t.id" :value="t.id" class="cp-tab"><component :is="t.icon" aria-hidden="true" />{{ t.label }}</TabsTrigger>
      </TabsList>
      <TabsContent value="servers" class="cp-panel">
        <McpServers ref="servers" :theme="theme" @changed="loadSummary" />
        <p class="mm-note">Chat can use the read-only tools you switch on here: pick them under <b>Tools</b> in the chat box. The default chat assistant does not call these tools yet; the other answer modes do.</p>
      </TabsContent>
      <TabsContent value="data" class="cp-panel">
        <div class="mm-conn-section-head"><div><h2>Data you can bring in</h2><p>Add an export to a chat as evidence, or connect the live account through an MCP server.</p></div></div>
        <div class="mm-conn-grid cp-grid">
          <article class="mm-conn-card">
            <div class="mm-conn-card-top"><span class="mm-conn-icon"><FolderOpen aria-hidden="true" /></span><div class="mm-conn-body"><div class="mm-conn-title"><h3>Saved experiments</h3><span class="mm-badge" :class="runs.length ? 'ok' : 'idle'">{{ runs.length ? `${runs.length} saved` : 'None yet' }}</span></div><p class="mm-conn-meta">Reports, buyer answers and activity from your earlier runs.</p></div></div>
            <div class="mm-conn-actions"><Button variant="outline" size="sm" as-child><RouterLink to="/workspace/reports">Open reports</RouterLink></Button></div>
          </article>
          <article v-for="s in sources" :key="s.name" class="mm-conn-card">
            <div class="mm-conn-card-top"><span class="mm-conn-icon"><BrandIcon v-if="s.brand" :brand="s.brand" :size="20" /><component :is="s.icon" v-else aria-hidden="true" /></span><div class="mm-conn-body"><div class="mm-conn-title"><h3>{{ s.name }}</h3><span class="mm-badge" :class="sourceStatus(s).tone">{{ sourceStatus(s).label }}</span></div><p class="mm-conn-meta">{{ s.description }}</p><p class="mm-conn-meta">Files: {{ s.files }}</p></div></div>
            <div class="mm-conn-actions"><Button variant="outline" size="sm" @click="attach"><Upload />Add a file in chat</Button><Button v-if="s.preset" variant="ghost" size="sm" @click="connectPreset(s.preset)"><Plug />{{ sourceStatus(s).connector ? 'Manage server' : 'Connect live' }}</Button></div>
          </article>
        </div>
        <p class="mm-note">Files are read as context for that chat. A listed account is not connected until its MCP server shows Connected.</p>
      </TabsContent>
      <TabsContent value="apps" class="cp-panel">
        <McpClientSetup />
      </TabsContent>
    </TabsRoot>
    <BrowserSupportRow />
    <WorkspaceSettings v-model:open="settingsOpen" initial-tab="models" :theme="theme" @saved="loadSummary" />
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import { AppWindow, ChartNoAxesCombined, ChevronRight, CircleAlert, ContactRound, Cpu, Database, FileText, FolderOpen, Megaphone, MousePointerClick, Plug, Upload, Wrench } from 'lucide-vue-next'
import { Button } from '../ui/button'
import BrandIcon from '../BrandIcon.vue'
import McpServers from './McpServers.vue'
import McpClientSetup from './McpClientSetup.vue'
import WorkspaceSettings from './WorkspaceSettings.vue'
import BrowserSupportRow from './browser/BrowserSupportRow.vue'
import { api } from '../../workspace/api.js'
import { connectionsSummary, connectorStatus } from '../../workspace/connections.js'

defineProps({ theme: { type: String, default: 'light' }, runs: { type: Array, default: () => [] } })
const route = useRoute(), router = useRouter(), uid = useId()
const tabs = [{ id: 'servers', label: 'MCP servers', icon: Plug }, { id: 'data', label: 'Data imports', icon: Database }, { id: 'apps', label: 'Use in your AI apps', icon: AppWindow }]
const tab = ref(tabs.some(t => t.id === route.query.tab) ? route.query.tab : 'servers')
const servers = ref(null), settingsOpen = ref(false), connectors = ref([]), models = ref([])
// loading until the first answer, so the chips never read "0 of 0" while the counts are on their way.
const summaryState = ref('loading'), loadedParts = ref({ connectors: false, models: false })
const summary = computed(() => connectionsSummary(connectors.value, models.value))
const sources = [
  { name: 'Google Analytics', brand: 'googleanalytics', icon: ChartNoAxesCombined, preset: 'Google Analytics', match: c => /analytics/i.test(c.name), files: 'GA4 CSV or JSON exports', description: 'Traffic, where visitors come from and what converts.' },
  { name: 'Meta Ads', brand: 'meta', icon: Megaphone, preset: 'Meta Ads', match: c => c.url.startsWith('https://mcp.facebook.com/'), files: 'Ads Manager CSV exports', description: 'Ad creative, audiences, spend and results.' },
  { name: 'Google Ads', brand: 'googleads', icon: MousePointerClick, files: 'campaign or search terms CSV', description: 'Campaign spend, clicks, conversions and search terms.' },
  { name: 'PostHog and product analytics', brand: 'posthog', icon: Database, files: 'HogQL, persons or events exports', description: 'Product events, funnels and retention.' },
  { name: 'Product documents', icon: FileText, files: 'PDF, Markdown or text', description: 'A product brief, research notes or a pitch.' },
  { name: 'Customer feedback', icon: ContactRound, files: 'reviews, survey CSV or interview notes', description: 'What real customers said, to ground the simulated people.' }
]
function sourceStatus(s) {
  const connector = s.match && connectors.value.find(s.match)
  if (connector) { const st = connectorStatus(connector); return { connector, tone: st.tone, label: st.tone === 'ok' ? 'Live account connected' : `MCP server: ${st.label.toLowerCase()}` } }
  return { connector: null, tone: 'idle', label: 'Import a file' }
}
async function loadSummary() {
  if (summaryState.value === 'error') summaryState.value = 'loading'
  const [c, m] = await Promise.allSettled([api('/api/workspace/connectors'), api('/api/workspace/models')])
  if (c.status === 'fulfilled') connectors.value = c.value
  if (m.status === 'fulfilled') models.value = m.value.models || []
  loadedParts.value = { connectors: c.status === 'fulfilled', models: m.status === 'fulfilled' }
  // One answer is enough to show counts; with neither, say so instead of showing zeros.
  summaryState.value = c.status === 'rejected' && m.status === 'rejected' ? 'error' : 'ready'
}
function select(id) { tab.value = id; router.replace({ query: { ...route.query, tab: id === 'servers' ? undefined : id } }) }
async function connectPreset(name) {
  select('servers'); await nextTick(); await nextTick()
  const existing = connectors.value.find(sources.find(s => s.preset === name).match)
  if (!existing) servers.value?.openAdd(name)
}
function attach() { router.push({ path: '/', query: { attach: '1' } }) }
watch(() => route.query.tab, value => { if (tabs.some(t => t.id === value)) tab.value = value; else if (!value) tab.value = 'servers' })
// On a phone the tab row scrolls sideways: keep the chosen tab in view.
watch(tab, value => nextTick(() => document.getElementById(`${uid}-${value}`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' })))
onMounted(() => document.getElementById(`${uid}-${tab.value}`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' }))
loadSummary()
</script>

<style scoped>
/* Summary chips: placeholders the same size while loading, and a plain message when nothing came back. */
.cp-summary-skeleton { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 20px; }
.cp-summary-skeleton i { display: block; height: 36px; width: 200px; max-width: 100%; border-radius: 10px; background: color-mix(in srgb, var(--line) 45%, var(--panel-2)); animation: cp-pulse 1.6s ease-in-out infinite; }
.cp-summary-skeleton i:nth-child(2) { width: 150px; }
.cp-summary-skeleton i:nth-child(3) { width: 230px; }
@keyframes cp-pulse { 50% { opacity: .55; } }
@media (prefers-reduced-motion: reduce) { .cp-summary-skeleton i { animation: none; } }
.cp-summary-error { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; margin: 0 0 20px; padding: 10px 12px; border: 1px solid color-mix(in srgb, var(--no) 35%, var(--line)); border-radius: 10px; background: color-mix(in srgb, var(--no) 7%, var(--panel)); color: var(--text); font-size: 13px; line-height: 1.5; }
.cp-summary-error > svg { color: var(--no); flex-shrink: 0; }
.cp-summary-error > span { flex: 1; min-width: 200px; }
.cp-summary-link { display: inline-flex; align-items: center; gap: 2px; margin-left: 4px; padding-left: 8px; border-left: 1px solid var(--line); color: var(--accent); font-weight: 550; }
.mm-conn-summary button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }

/* Page-level tabs: one segmented control. Sub-tabs inside a panel use the underline style (McpClientSetup). */
.cp-tabs { display: inline-flex; align-items: center; gap: 4px; max-width: 100%; margin: 0 0 22px; padding: 4px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel-2); overflow-x: auto; scrollbar-width: none; }
.cp-tabs::-webkit-scrollbar { display: none; }
.cp-tab { display: inline-flex; flex-shrink: 0; align-items: center; gap: 8px; min-height: 36px; padding: 0 14px; border: 1px solid transparent; border-radius: 8px; background: transparent; color: var(--muted); font-size: 13px; font-weight: 500; line-height: 1.4; white-space: nowrap; cursor: pointer; }
.cp-tab :deep(svg) { width: 16px; height: 16px; flex-shrink: 0; }
.cp-tab:hover { color: var(--text); }
.cp-tab[data-state='active'] { border-color: var(--line); background: var(--panel); color: var(--text); font-weight: 600; box-shadow: 0 1px 3px rgb(30 30 60 / 8%); }
.cp-tab:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.cp-panel:focus-visible { outline: 2px solid var(--accent); outline-offset: 4px; border-radius: 6px; }
.cp-grid > .mm-conn-card .mm-conn-actions { padding-top: 14px; }
/* A link styled as an outline button had a text-coloured border; match the other outline buttons. */
.cp-grid a[data-slot='button'][data-variant='outline'] { border-color: var(--line); text-decoration: none; }
@media (max-width: 760px) {
  .cp-tabs { display: flex; width: 100%; }
  .cp-tab { flex: 1 0 auto; justify-content: center; min-height: 40px; padding: 0 12px; }
}
@media (pointer: coarse) { .cp-tab { min-height: 44px; } }
</style>
