<template>
  <section class="run-chat-card" :aria-label="`Saved run: ${stats.title || name}`">
    <LoadingSkeleton v-if="loading" variant="cards" :lines="2" label="Opening the saved run" />
    <p v-else-if="error && !detail" class="rcc-error" role="alert">{{ loadProblem(error) === 'missing' ? `No saved run is called ${name}. It may have been moved or deleted.` : `Could not open this saved run: ${error}` }} <button v-if="loadProblem(error) !== 'missing'" type="button" class="rcc-link" @click="load">Try again</button></p>
    <template v-else-if="detail">
      <header class="rcc-head">
        <div class="rcc-title">
          <span class="rcc-kicker"><FileChartColumn :size="13" aria-hidden="true" />Saved run<template v-if="stats.folder && stats.folder !== stats.title"> · <code>{{ stats.folder }}</code></template><template v-if="status.label"> · {{ status.label }}</template></span>
          <h3 :title="stats.title || name">{{ stats.title || name }}</h3>
        </div>
        <span v-if="stats.decision" class="rcc-verdict rcc-verdict-badge"><span class="sr-only">Verdict: </span><VerdictBadge :decision="stats.decision" :label="stats.decisionLabel" size="sm" /></span>
        <!-- [run-index] a verdict derived from the run's index when the run saved none; "No verdict yet" only when nothing can be derived -->
        <span v-else-if="indexVerdict" class="rcc-verdict rcc-verdict-badge"><span class="sr-only">Derived verdict: </span><VerdictBadge :decision="indexVerdict" :label="`Derived: ${decisionText(indexVerdict)}`" size="sm" /></span>
        <span v-else class="dw-decision rcc-verdict">No verdict yet</span>
      </header>
      <p v-if="stats.summary" class="rcc-summary">{{ stats.summary }}</p>
      <ul v-if="stats.numbers.length" class="rcc-numbers" aria-label="Key numbers, simulated">
        <li v-for="n in stats.numbers" :key="n.key"><b>{{ n.value }}</b><span>{{ n.label }}</span><small v-if="n.note">{{ n.note }}</small></li>
      </ul>

      <p v-if="error" class="rcc-error rcc-inline-error" role="alert">{{ error }}</p>

      <div class="rcc-tabs" role="tablist" :aria-label="`Views of ${stats.title || name}`" @keydown="onTabKey">
        <button v-for="t in tabs" :id="`${uid}-tab-${t.id}`" :key="t.id" type="button" role="tab" :aria-selected="tab === t.id" :aria-controls="`${uid}-panel-${t.id}`" :tabindex="tab === t.id ? 0 : -1" @click="select(t.id)">{{ t.label }}</button>
      </div>

      <template v-for="t in tabs" :key="t.id">
        <div v-if="visited.has(t.id)" v-show="tab === t.id" :id="`${uid}-panel-${t.id}`" class="rcc-panel" role="tabpanel" :aria-labelledby="`${uid}-tab-${t.id}`" tabindex="0">
          <template v-if="t.id === 'results'">
            <LoadingSkeleton v-if="results.loading" variant="cards" :lines="4" label="Loading the results" />
            <p v-else-if="results.error" class="rcc-error" role="alert">{{ results.error }} <button type="button" class="rcc-link" @click="loadResults">Try again</button></p>
            <ReadableReport v-else-if="results.report" :report="results.report" />
            <ResultsSummary v-else :name="name" :theme="theme" @loaded="(d) => { indexVerdict = d?.decision?.decision || '' }" /><!-- [run-index] results from the run index -->
            <div v-if="detail.files?.length" class="rcc-more">
              <button type="button" class="rcc-link" :aria-expanded="allReports" @click="allReports = !allReports">{{ allReports ? 'Hide saved reports' : `Browse all ${detail.files.length} saved reports` }}</button>
            </div>
            <ReportBrowser v-if="allReports" :name="name" :files="detail.files || []" initial-view="reports" :theme="theme" review-disabled />
          </template>

          <RunAudienceCard v-else-if="t.id === 'market'" class="rcc-audience" :name="name" :theme="theme" />

          <PeopleExplorer v-else-if="t.id === 'people'" compact :name="name" :theme="theme" :initial-filters="peopleFilters" @ask="(p) => act('ask', p)" />

          <template v-else-if="t.id === 'thinking'">
            <LoadingSkeleton v-if="buyers.loading" :lines="5" label="Loading what the buyers said" />
            <p v-else-if="buyers.error" class="rcc-error" role="alert">{{ buyers.error }} <button type="button" class="rcc-link" @click="loadBuyers">Try again</button></p>
            <p v-else-if="buyers.loaded && !buyers.survey && !buyers.feed && !buyers.stream" class="rcc-empty">No buyer survey or saved thoughts in this run.</p>
            <BuyerResponses v-else-if="buyers.loaded" :survey="buyers.survey" :feed="buyers.feed" :stream="buyers.stream" :index="buyers.index" :initial-filters="responseFilters" @ask="askById" />
          </template>

          <template v-else-if="t.id === 'activity'">
            <LoadingSkeleton v-if="activity.loading" :lines="6" label="Loading the recorded activity" />
            <p v-else-if="activity.error" class="rcc-error" role="alert">{{ activity.error }} <button type="button" class="rcc-link" @click="loadActivity">Try again</button></p>
            <template v-else-if="activity.loaded">
              <RunActivity :timeline="activity.timeline" :panel="activity.panel" :agents="activity.agents" :index="activity.index" :theme="theme" />
            </template>
          </template>

          <SocialFeedPlatform v-else-if="t.id === 'feed' && feedReady" :name="name" :files="detail.files || []" />
          <p v-else-if="t.id === 'feed'" class="rcc-empty">No social posts were saved in this run.</p>

          <LandingAnalysis v-else-if="t.id === 'landing'" :name="name" :files="detail.files || []" :title="stats.title || name" :level="4" @prompt="landingPrompt" />

          <template v-else-if="t.id === 'brain'">
            <LoadingSkeleton v-if="brain.loading" :lines="4" label="Loading the brain response" />
            <p v-else-if="brain.error" class="rcc-error" role="alert">{{ brain.error }} <button type="button" class="rcc-link" @click="loadBrain">Try again</button></p>
            <BrainResponseSection v-else-if="brainReady" :brain="brain.data" :feed="brain.feed" :theme="theme" />
            <p v-else-if="brain.loaded" class="rcc-empty rcc-empty-row"><span>This run saved no brain response.</span><InfoHint :theme="theme" label="About the brain response">An optional research add-on (TRIBE v2) that runs on your own server.</InfoHint></p>
          </template>
        </div>
      </template>

      <footer v-if="isPhone" class="rcc-actions" aria-label="Run actions">
        <button type="button" :title="spendHint" @click="act('ask')"><MessageCircleQuestion :size="15" aria-hidden="true" />Ask a person</button>
        <RouterLink :to="fullPageLink"><ExternalLink :size="15" aria-hidden="true" />Open full page</RouterLink>
        <Popover v-model:open="moreOpen">
          <PopoverTrigger as-child><button type="button" class="rcc-more-btn"><Ellipsis :size="15" aria-hidden="true" />More actions</button></PopoverTrigger>
          <PopoverContent class="ws-overlay rcc-compare-menu" :data-theme="theme" align="end">
            <button type="button" :title="spendHint" @click="moreOpen = false; act('focus')"><span><UsersRound :size="15" aria-hidden="true" />Run a focus group</span></button>
            <button v-if="downloadFile" type="button" :disabled="downloading" @click="moreOpen = false; save()"><span><Download :size="15" aria-hidden="true" />{{ downloading ? 'Downloading…' : 'Download report' }}</span></button>
            <button type="button" @click="copyLink"><span><Link2 :size="15" aria-hidden="true" />{{ copiedLink ? 'Link copied' : 'Copy link' }}</span></button>
            <button v-if="signedIn && canEdit && inWorkspace === false" type="button" :disabled="indexBusy" @click="addToWorkspace"><span>Add to this workspace</span></button>
            <button v-else-if="signedIn && canEdit && inWorkspace" type="button" :disabled="indexBusy" @click="removeFromWorkspace"><span>Remove from this workspace</span></button>
            <template v-if="choices.length">
              <button v-for="c in choices" :key="c.name" type="button" @click="moreOpen = false; compareWith(c.name)"><span>{{ c.title }}</span><small v-if="c.decision" class="dw-decision" :class="decisionTone(c.decision)">{{ decisionText(c.decision) }}</small></button>
            </template>
          </PopoverContent>
        </Popover>
      </footer>
      <footer v-else class="rcc-actions" aria-label="Run actions">
        <button type="button" :title="spendHint" @click="act('ask')"><MessageCircleQuestion :size="15" aria-hidden="true" />Ask a person</button>
        <button type="button" :title="spendHint" @click="act('focus')"><UsersRound :size="15" aria-hidden="true" />Run a focus group</button>
        <Popover v-model:open="compareOpen">
          <PopoverTrigger as-child><button type="button" :disabled="!choices.length" :title="choices.length ? 'Compare side by side, free' : 'Save a second run to compare'"><GitCompare :size="15" aria-hidden="true" />Compare with…</button></PopoverTrigger>
          <PopoverContent class="ws-overlay rcc-compare-menu" :data-theme="theme" align="start">
            <button v-for="c in choices" :key="c.name" type="button" @click="compareWith(c.name)"><span>{{ c.title }}</span><small v-if="c.decision" class="dw-decision" :class="decisionTone(c.decision)">{{ decisionText(c.decision) }}</small></button>
          </PopoverContent>
        </Popover>
        <button type="button" @click="copyLink"><Link2 :size="15" aria-hidden="true" />{{ copiedLink ? 'Link copied' : 'Copy link' }}</button>
        <button v-if="signedIn && canEdit && inWorkspace === false" type="button" :disabled="indexBusy" @click="addToWorkspace">Add to this workspace</button>
        <button v-else-if="signedIn && canEdit && inWorkspace" type="button" :disabled="indexBusy" @click="removeFromWorkspace">Remove from this workspace</button>
        <RouterLink :to="fullPageLink"><ExternalLink :size="15" aria-hidden="true" />Open full page</RouterLink>
        <button v-if="downloadFile" type="button" :disabled="downloading" @click="save"><Download :size="15" aria-hidden="true" />{{ downloading ? 'Downloading…' : 'Download report' }}</button>
      </footer>
    </template>
  </section>
</template>
<script setup>
import { computed, defineAsyncComponent, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, useId, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { Download, Ellipsis, ExternalLink, FileChartColumn, GitCompare, Link2, MessageCircleQuestion, UsersRound } from 'lucide-vue-next'
import { Popover, PopoverContent, PopoverTrigger } from '../ui/popover'
import LoadingSkeleton from './LoadingSkeleton.vue'
import VerdictBadge from '../fx/VerdictBadge.vue'
import ReadableReport from './ReadableReport.vue'
import { api, download } from '../../workspace/api.js'
import { canEdit, signedIn } from '../../workspace/account.js'
import { presentReport } from '../../workspace/reportPresentation.js'
import { decisionText, decisionTone } from '../../workspace/compareRuns.js'
import { brainRows } from '../../workspace/brainResponse.js'
import { cardTabs, compareChoices, fullPageTab, hasFeed, loadProblem, moveTab, queryForTab, reportDownloadFile, resultsFile, runCardStats, savedStatus, tabForView } from '../../workspace/runCard.js'
import { runPageLink } from '../../router/links.js'
import InfoHint from './InfoHint.vue'
// each tab's view loads on first use: a skeleton while its code arrives, a plain message if it cannot load
const lazy = (loader, label) => defineAsyncComponent({
  loader, delay: 120,
  loadingComponent: { render: () => h(LoadingSkeleton, { lines: 4, label }) },
  errorComponent: { render: () => h('p', { class: 'ws-empty', role: 'alert' }, 'This view could not load. Reload the page to try again.') }
})
const RunAudienceCard = lazy(() => import('./RunAudienceCard.vue'), 'Loading the audience')
const PeopleExplorer = lazy(() => import('./PeopleExplorer.vue'), 'Loading the simulated people')
const SocialFeedPlatform = lazy(() => import('./SocialFeedPlatform.vue'), 'Loading the social feed')
const ReportBrowser = lazy(() => import('./ReportBrowser.vue'), 'Loading the saved reports')
const LandingAnalysis = lazy(() => import('./LandingAnalysis.vue'), 'Loading the landing page analysis')
const BuyerResponses = lazy(() => import('./BuyerResponses.vue'), 'Loading what the buyers said')
const RunActivity = lazy(() => import('./RunActivity.vue'), 'Loading the recorded activity')
const BrainResponseSection = lazy(() => import('./BrainResponseSection.vue'), 'Loading the brain response')
const ResultsSummary = lazy(() => import('./results/ResultsSummary.vue'), 'Reading the run') // [run-index]

const copiedLink = ref(false)
const inWorkspace = ref(null)
const indexBusy = ref(false)
async function copyLink() {
  try {
    await navigator.clipboard.writeText(new URL(runPageLink(props.name), location.origin).toString())
    copiedLink.value = true
    setTimeout(() => { copiedLink.value = false }, 2000)
  } catch { /* the browser refused the clipboard */ }
}
async function loadIndex() {
  if (!signedIn.value) return
  try {
    const data = await api('/api/workspace/runs-index')
    inWorkspace.value = (data.runs || []).some(run => (typeof run === 'string' ? run : run.name) === props.name)
  } catch { /* membership is a hint; the buttons stay hidden */ }
}
async function addToWorkspace() {
  indexBusy.value = true
  try {
    await api('/api/workspace/runs-index', { method: 'POST', body: { name: props.name } })
    inWorkspace.value = true
    window.dispatchEvent(new Event('mm-runs-updated'))
  } catch { /* the server explains in the shell's error banner */ } finally { indexBusy.value = false }
}
async function removeFromWorkspace() {
  indexBusy.value = true
  try {
    await api(`/api/workspace/runs-index/${encodeURIComponent(props.name)}`, { method: 'DELETE' })
    inWorkspace.value = false
    window.dispatchEvent(new Event('mm-runs-updated'))
  } catch { /* keep the current state */ } finally { indexBusy.value = false }
}
onMounted(loadIndex)
const props = defineProps({
  name: { type: String, required: true },
  initialTab: { type: String, default: 'results' },
  initialVerdict: { type: String, default: '' },
  // filters from the chat for the People and Buyer responses tabs ({ country, segment, verdict, objection, query })
  filters: { type: Object, default: null },
  runs: { type: Array, default: () => [] },
  theme: { type: String, default: 'light' }
})
const emit = defineEmits(['action', 'update:tab', 'loaded'])
const uid = useId()
const detail = ref(null), loading = ref(true), error = ref('')
const tab = ref(tabForView(props.initialTab)), visited = reactive(new Set([tab.value]))
const allReports = ref(false), compareOpen = ref(false), moreOpen = ref(false), downloading = ref(false)
const results = reactive({ loading: false, error: '', report: null })
const buyers = reactive({ loading: false, error: '', survey: null, feed: null, stream: null, index: [], loaded: false })
const activity = reactive({ loading: false, loaded: false, error: '', timeline: [], agents: [], panel: null, index: null })
const brain = reactive({ loading: false, loaded: false, error: '', data: null, feed: null })
// config.json's persona_index once read (undefined until then): tells people from accounts in the header numbers
const savedIndex = ref(undefined)
// at phone width the action row keeps two actions and puts the rest under "More actions"
const phoneQuery = typeof matchMedia === 'function' ? matchMedia('(max-width: 600px)') : null
const isPhone = ref(!!phoneQuery?.matches)
const onPhoneChange = (e) => { isPhone.value = e.matches; moreOpen.value = false; compareOpen.value = false }
onMounted(() => phoneQuery?.addEventListener?.('change', onPhoneChange))
onBeforeUnmount(() => phoneQuery?.removeEventListener?.('change', onPhoneChange))
const startVerdict = ['yes', 'maybe', 'no'].includes(props.initialVerdict) ? props.initialVerdict : ''
const peopleFilters = computed(() => (props.filters && Object.keys(props.filters).length ? props.filters : null))
// Buyer responses has no country chip: a country becomes a search over names and places
const responseFilters = computed(() => {
  const f = { ...(props.filters || {}) }
  if (startVerdict && !f.verdict) f.verdict = startVerdict
  if (f.country && !f.query) f.query = f.country
  delete f.country; delete f.gender
  return Object.keys(f).length ? f : null
})
const spendHint = 'Uses model calls. You see the cost and approve it first.'

const stats = computed(() => runCardStats(detail.value, { index: savedIndex.value }))
// [run-index] with no saved verdict the badge asks the run index, which derives one only when the answers support it
const indexVerdict = ref('')
watch(() => (detail.value && !stats.value.decision ? props.name : ''), async (run) => {
  indexVerdict.value = ''
  if (!run) return
  try {
    const d = await api(`/api/workspace/runs/${encodeURIComponent(run)}/results`)
    if (run === props.name) indexVerdict.value = d?.decision?.decision || ''
  } catch { /* the badge stays "No verdict yet" */ }
}, { immediate: true })
const status = computed(() => savedStatus(detail.value))
const fullPageLink = computed(() => ({ path: runPageLink(props.name), query: queryForTab({}, fullPageTab(tab.value)) }))
const tabs = computed(() => cardTabs(detail.value?.files, tab.value))
const brainReady = computed(() => brainRows(brain.data, brain.feed).length > 0)
const choices = computed(() => compareChoices(props.runs, props.name))
const downloadFile = computed(() => reportDownloadFile(detail.value?.files))
const feedReady = computed(() => hasFeed(detail.value?.files))
const enc = () => encodeURIComponent(props.name)
let ticket = 0

async function load() {
  const mine = ++ticket
  loading.value = true; error.value = ''
  try {
    const d = await api(`/api/runs/${enc()}`)
    if (mine !== ticket) return
    detail.value = d
    error.value = ''
    emit('loaded', d)
    // without a people count in the summary, read config.json once so a seed-only run says "accounts", not "people"
    if (typeof d?.summary?.marketing?.people !== 'number' && (d.files || []).includes('config.json')) {
      readFile('config.json').then((c) => { if (mine === ticket) savedIndex.value = Array.isArray(c?.persona_index) ? c.persona_index : [] }).catch(() => {})
    }
    for (const id of visited) openTab(id)
    revealTab(tab.value)
  } catch (e) { if (mine === ticket) error.value = e.message || 'Could not open this saved run.' }
  finally { if (mine === ticket) loading.value = false }
}
// the tab loads below belong to one run: each takes the run's ticket and drops its result when the run changed
let runTicket = 0
async function loadResults() {
  const mine = runTicket
  const file = resultsFile(detail.value?.files)
  results.error = ''
  if (file === 'summary.json' && detail.value?.summary && Object.keys(detail.value.summary).length) { results.report = withoutHeaderCards(presentReport('summary.json', detail.value.summary)); return }
  if (!file) { results.report = null; return }
  results.loading = true
  try {
    // agent_stats needs the run's persona index to tell people from brand and community accounts
    const index = file === 'agent_stats.json' && detail.value?.files?.includes('config.json')
      ? (await api(`/api/runs/${enc()}/files/config.json`).catch(() => null))?.persona_index ?? null : null
    const report = withoutHeaderCards(presentReport(file, await api(`/api/runs/${enc()}/files/${file}`), Array.isArray(index) ? index : null))
    if (mine === runTicket) results.report = report
  } catch (e) { if (mine === runTicket) results.error = e.message } finally { if (mine === runTicket) results.loading = false }
}
// the card header already shows the verdict, people, would buy and maybe; the Results tab keeps the rest
function withoutHeaderCards(report) {
  if (!report?.cards) return report
  // nothing left once the header numbers are taken out (a seed-only run): show the empty note instead
  const rest = report.cards.filter((c) => !/^(decision|simulated people|people|would buy|maybe|would not|agents in the social run)$/i.test(String(c.label || '').trim()))
  if (!rest.length && !(report.sections || []).length) return null
  return { ...report, cards: rest }
}
// one read per saved file, shared by the tabs that need it
const reads = new Map()
function readFile(file) {
  if (!(detail.value?.files || []).includes(file)) return Promise.resolve(null)
  if (!reads.has(file)) reads.set(file, api(`/api/runs/${enc()}/files/${file}`).catch((e) => { reads.delete(file); throw e }))
  return reads.get(file)
}
async function loadBuyers() {
  const mine = runTicket
  buyers.error = ''; buyers.loading = true
  try {
    const [survey, feed, stream, config] = await Promise.all(['survey.json', 'feed_test.json', 'thought_stream.json', 'config.json'].map((f) => readFile(f).catch(() => null)))
    if (mine === runTicket) Object.assign(buyers, { survey, feed, stream, index: Array.isArray(config?.persona_index) ? config.persona_index : [], loaded: true })
  } catch (e) { if (mine === runTicket) buyers.error = e.message } finally { if (mine === runTicket) buyers.loading = false }
}
// a file that failed to load is reported; a file the run never saved is simply absent
async function settle(files) {
  const out = await Promise.allSettled(files.map((f) => readFile(f)))
  const failed = out.map((r, i) => (r.status === 'rejected' ? `${files[i]}: ${r.reason?.message || 'could not load'}` : '')).filter(Boolean)
  return { values: out.map((r) => (r.status === 'fulfilled' ? r.value : null)), failed }
}
async function loadActivity() {
  const mine = runTicket
  activity.loading = true; activity.error = ''
  const { values: [timeline, stats, panel, config], failed } = await settle(['timeline.json', 'agent_stats.json', 'analyst_panel.json', 'config.json'])
  if (mine !== runTicket) return
  activity.timeline = Array.isArray(timeline) ? timeline : []
  activity.agents = Array.isArray(stats) ? stats : Array.isArray(stats?.agents) ? stats.agents : []
  activity.panel = panel && typeof panel === 'object' ? panel : null
  activity.index = (detail.value?.files || []).includes('config.json') && config ? (Array.isArray(config.persona_index) ? config.persona_index : []) : null
  activity.error = failed.length && !activity.timeline.length && !activity.agents.length && !activity.panel ? `Could not load the recorded activity (${failed.join('; ')}).` : ''
  activity.loaded = true; activity.loading = false
}
async function loadBrain() {
  const mine = runTicket
  brain.loading = true; brain.error = ''
  const { values: [data, feed], failed } = await settle(['brain_response.json', 'feed_test.json'])
  if (mine !== runTicket) return
  Object.assign(brain, { data, feed, loaded: true, loading: false, error: failed.length && !data ? `Could not load the brain response (${failed.join('; ')}).` : '' })
}
// each tab reads its own files the first time it opens
function openTab(id) {
  if (!detail.value) return
  if (id === 'results' && !results.report && !results.loading) loadResults()
  if (id === 'thinking' && !buyers.loaded && !buyers.loading) loadBuyers()
  if (id === 'activity' && !activity.loaded && !activity.loading) loadActivity()
  if (id === 'brain' && !brain.loaded && !brain.loading) loadBrain()
}
function select(id) {
  tab.value = id; visited.add(id); openTab(id); emit('update:tab', id)
  revealTab(id)
}
// on a phone the tab row scrolls sideways: keep the selected tab in view without moving the page
function revealTab(id) {
  nextTick(() => {
    const el = document.getElementById(`${uid}-tab-${id}`), row = el?.parentElement
    if (!el || !row || row.scrollWidth <= row.clientWidth) return
    const left = el.getBoundingClientRect().left - row.getBoundingClientRect().left + row.scrollLeft, right = left + el.offsetWidth
    if (left < row.scrollLeft) row.scrollLeft = Math.max(0, left - 12)
    else if (right > row.scrollLeft + row.clientWidth) row.scrollLeft = right - row.clientWidth + 12
  })
}
function onTabKey(event) {
  const next = moveTab(tabs.value, tab.value, event.key)
  if (!next) return
  event.preventDefault()
  select(next)
  nextTick(() => document.getElementById(`${uid}-tab-${next}`)?.focus())
}
// another run: forget everything about the previous one, so a failed load never shows the old run's card or errors
watch(() => props.name, () => {
  runTicket++
  reads.clear(); allReports.value = false
  detail.value = null; error.value = ''
  Object.assign(results, { loading: false, error: '', report: null })
  Object.assign(buyers, { loading: false, error: '', survey: null, feed: null, stream: null, index: [], loaded: false })
  Object.assign(activity, { loading: false, loaded: false, error: '', timeline: [], agents: [], panel: null, index: null })
  savedIndex.value = undefined
  Object.assign(brain, { loading: false, loaded: false, error: '', data: null, feed: null })
  load()
}, { immediate: true })

// Buyer responses gives a person id; the name comes from the saved persona index
function askById(id) {
  const p = buyers.index.find((x) => String(x.agent_id) === String(id))
  act('ask', { id: String(id), name: p?.name || '' })
}
function act(type, person) { emit('action', { type, run: props.name, title: stats.value.title || props.name, ...(person ? { person } : {}) }) }
// landing analysis: a fix goes to the chat agent (cost on its approval card first); "Test a landing page" only fills the box
function landingPrompt({ text, send } = {}) { if (text) emit('action', { type: send ? 'agent-prompt' : 'draft', run: props.name, title: stats.value.title || props.name, prompt: text }) }
function compareWith(other) { compareOpen.value = false; emit('action', { type: 'compare', run: props.name, other, title: stats.value.title || props.name }) }
async function save() {
  if (!downloadFile.value) return
  downloading.value = true
  try { await download(props.name, downloadFile.value) } catch (e) { error.value = e.message } finally { downloading.value = false }
}
</script>
<style scoped>
.run-chat-card { margin-top: 14px; border: 1px solid var(--line); border-radius: 16px; background: var(--panel); min-width: 0; overflow: hidden; box-shadow: 0 1px 2px rgb(20 20 40 / 3%); }
.run-chat-card > .ws-skeleton, .run-chat-card > .rcc-error { padding: 18px; }
.rcc-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 16px 18px 0; }
.rcc-title { min-width: 0; }
.rcc-kicker { display: inline-flex; align-items: center; gap: 5px; font-size: var(--text-caption); font-weight: 550; color: var(--muted); }
.rcc-title h3 { margin: 4px 0 0; font-size: 15px; font-weight: 600; line-height: 1.4; letter-spacing: -.1px; overflow: hidden; text-overflow: ellipsis; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow-wrap: anywhere; }
.rcc-verdict { flex-shrink: 0; margin-top: 2px; font-size: var(--text-caption); font-weight: 550; line-height: 1.7; padding: 1px 10px; white-space: nowrap; }
.rcc-verdict b { font-weight: 700; }
.rcc-verdict-badge { padding: 0; line-height: 1; }
.rcc-summary { margin: 8px 18px 0; font-size: 13px; line-height: 1.6; color: var(--text); }
.rcc-numbers { list-style: none; margin: 12px 0 0; padding: 0 18px; display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 8px; }
.rcc-numbers li { display: grid; gap: 1px; padding: 9px 12px; border-radius: 11px; background: var(--panel-2); min-width: 0; }
.rcc-numbers b { font-size: 17px; font-weight: 650; line-height: 1.3; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.rcc-numbers span { font-size: 12px; color: var(--text); }
.rcc-numbers small { font-size: var(--text-caption); color: var(--warm); }
/* line tabs, the same look as the run page; the first tab's text lines up with the title above */
.rcc-tabs { display: flex; flex-wrap: nowrap; gap: 20px; margin-top: 14px; padding: 0 18px; border-bottom: 1px solid var(--line); overflow-x: auto; scrollbar-width: none; overscroll-behavior-x: contain; }
.rcc-tabs::-webkit-scrollbar { display: none; }
.rcc-tabs [role='tab'] { position: relative; flex: 0 0 auto; min-height: 42px; padding: 0; border: 0; background: none; color: var(--muted); font: inherit; font-size: 13px; font-weight: 500; white-space: nowrap; cursor: pointer; }
.rcc-tabs [role='tab']:hover { color: var(--text); }
.rcc-tabs [role='tab'][aria-selected='true'] { color: var(--text); font-weight: 600; }
.rcc-tabs [role='tab'][aria-selected='true']::after { content: ''; position: absolute; left: 0; right: 0; bottom: -1px; height: 2px; border-radius: 2px; background: var(--accent); }
.rcc-kicker code { font-size: var(--text-caption); color: var(--muted); }
.rcc-inline-error { margin: 10px 18px 0; padding: 8px 12px; border: 1px solid color-mix(in srgb, var(--no) 40%, var(--line)); border-radius: 10px; background: color-mix(in srgb, var(--no) 7%, var(--panel)); }
.rcc-panel { padding: 16px 18px; min-width: 0; max-height: 640px; overflow: auto; overscroll-behavior: contain; }
.rcc-panel :deep(.report-browser) { margin-top: 12px; }
.rcc-audience { margin: 0 !important; padding: 0 !important; border: 0 !important; border-radius: 0 !important; }
.rcc-panel :deep(.social-feed-platform), .rcc-panel :deep(.social-feed-card) { padding: 0; }
.rcc-more { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--line); }
.rcc-link { display: inline-flex; align-items: center; min-height: 32px; padding: 0; border: 0; background: none; color: var(--accent); font: inherit; font-size: 12.5px; font-weight: 550; cursor: pointer; text-underline-offset: 3px; }
.rcc-link:hover { text-decoration: underline; }
.rcc-empty { margin: 0; padding: 18px; border: 1px dashed var(--line); border-radius: 12px; color: var(--muted); font-size: 12.5px; line-height: 1.6; text-align: center; }
.rcc-error { margin: 0; font-size: 12.5px; color: var(--text); }
.rcc-note { margin: 12px 0 0; font-size: var(--text-caption); line-height: 1.6; color: var(--muted); }
.rcc-actions { display: flex; flex-wrap: wrap; gap: 6px; padding: 12px 18px 0; border-top: 1px solid var(--line); }
.rcc-actions > button, .rcc-actions > a { display: inline-flex; align-items: center; gap: 6px; min-height: 34px; padding: 6px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel); color: var(--text); font: inherit; font-size: 12.5px; font-weight: 500; text-decoration: none; cursor: pointer; white-space: nowrap; }
.rcc-actions > button:hover:not(:disabled), .rcc-actions > a:hover { background: var(--panel-2); border-color: color-mix(in srgb, var(--accent) 35%, var(--line)); }
.rcc-actions > button:disabled { opacity: .5; cursor: not-allowed; }
.rcc-actions svg { color: var(--muted); flex-shrink: 0; }
.rcc-foot { padding: 0 18px 14px; margin-top: 8px; }
:global(.rcc-compare-menu.ws-overlay) { width: 300px !important; max-width: calc(100vw - 32px); padding: 6px !important; background: var(--panel) !important; color: var(--text) !important; border-color: var(--line) !important; border-radius: 12px !important; }
:global(.rcc-compare-menu > p) { margin: 4px 8px 6px; font-size: var(--text-caption); color: var(--muted); }
:global(.rcc-compare-menu > button > span:has(svg)) { display: inline-flex; align-items: center; gap: 8px; }
:global(.rcc-compare-menu > button:disabled) { opacity: .5; cursor: not-allowed; }
:global(.rcc-compare-menu > button) { display: flex; align-items: center; justify-content: space-between; gap: 10px; width: 100%; min-height: 44px; padding: 8px 10px; border: 0; border-radius: 8px; background: transparent; color: var(--text); font: inherit; font-size: 13px; text-align: left; cursor: pointer; }
:global(.rcc-compare-menu > button:hover), :global(.rcc-compare-menu > button:focus-visible) { background: var(--panel-2); }
:global(.rcc-compare-menu > button > span) { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
:global(.rcc-compare-menu > button > small) { flex-shrink: 0; }
@media (max-width: 600px) {
  .rcc-head { flex-direction: column; gap: 8px; padding: 14px 14px 0; }
  .rcc-summary { margin-inline: 14px; }
  .rcc-numbers { padding: 0 14px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .rcc-tabs { padding-inline: 14px; gap: 18px; }
  .rcc-tabs [role='tab'] { min-height: 44px; }
  .rcc-inline-error { margin-inline: 14px; }
  .rcc-panel { padding: 14px; max-height: none; }
  .rcc-actions { padding: 12px 14px 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .rcc-actions > button, .rcc-actions > a { min-height: 44px; justify-content: center; white-space: normal; text-align: center; line-height: 1.3; }
  .rcc-actions > .rcc-more-btn { grid-column: 1 / -1; }
  .rcc-foot { padding: 0 14px 14px; }
}
.rcc-actions { padding-bottom: 14px; }
.rcc-empty-row { display: flex; align-items: center; gap: 6px; }
/* the shared ring, drawn inside where the tab row clips its edges */
.rcc-tabs [role='tab']:focus-visible { outline-offset: -2px; border-radius: 6px; }
.rcc-panel:focus-visible { outline-offset: -2px; }
</style>
