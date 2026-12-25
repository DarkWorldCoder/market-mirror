<template>
  <div class="run-page">
    <div v-if="loading && !detail" class="run-state">
      <LoadingSkeleton variant="cards" :lines="6" label="Loading the run" />
    </div>

    <div v-else-if="!detail" class="run-state">
      <FxEmptyState
        class="run-empty"
        :heading-level="1"
        :icon="problem === 'missing' ? FileQuestion : CloudOff"
        :title="problem === 'missing' ? 'This run does not exist' : 'Could not open this run'"
        :description="problem === 'missing' ? `No saved run is called “${name}”. It may have been moved, renamed or deleted.` : `The local MarketMirror service did not answer. ${error || ''}`.trim()"
      >
        <!-- outline buttons: the default (filled) variant's text colour is not settled across the themes yet (WP1) -->
        <Button v-if="problem !== 'missing'" variant="outline" size="sm" @click="load()"><RotateCw aria-hidden="true" />Try again</Button>
        <Button as-child variant="outline" size="sm"><RouterLink to="/workspace/reports" class="run-empty-link">Go to Reports</RouterLink></Button>
      </FxEmptyState>
    </div>

    <template v-else>
      <header class="run-head">
        <div class="run-head-text">
          <h1 :title="heading.title">{{ heading.title }}</h1>
          <p class="run-meta">
            <span v-if="decision" class="run-verdict"><span class="sr-only">Verdict: </span><VerdictBadge :decision="decision" :label="decisionText(decision)" size="sm" /></span>
            <span v-else class="dw-decision">No verdict saved</span>
            <span class="run-meta-item">Run <code :title="`Run folder: ${name}`">{{ name }}</code></span>
            <span v-if="savedText" class="run-meta-item">{{ savedText }}</span>
            <span v-if="status.label" class="run-meta-item" :class="status.live ? 'run-live' : 'run-stale'" :title="status.stale ? 'The run saved a running status and has not changed since. It is not running now and may not have finished.' : ''"><i aria-hidden="true"></i>{{ status.label }}</span>
          </p>
        </div>
        <div class="run-actions" aria-label="Run actions" role="group">
          <Button v-if="detail.has_dashboard || (detail.files || []).includes('dashboard.html')" variant="outline" size="sm" :disabled="opening" @click="openDashboard"><LayoutDashboard aria-hidden="true" />Open dashboard</Button>
          <Button v-if="downloadFile" variant="outline" size="sm" :disabled="downloading" @click="fetchFile(downloadFile)"><Download aria-hidden="true" />{{ downloading ? 'Downloading…' : 'Download report' }}</Button>
        </div>
      </header>

      <p v-if="error" class="run-alert" role="alert">
        <TriangleAlert :size="16" aria-hidden="true" /><span>{{ error }}</span>
        <Button variant="outline" size="sm" @click="load(true, true)">Try again</Button>
      </p>

      <div class="run-tabs" role="tablist" aria-label="Run views" @keydown="onTabKey">
        <button v-for="t in tabs" :id="`${tabId}-${t.id}`" :key="t.id" type="button" role="tab" :tabindex="tab === t.id ? 0 : -1" :aria-controls="`${tabId}-panel-${t.id}`" :aria-selected="tab === t.id" @click="selectTab(t.id)">
          {{ t.label }}
        </button>
      </div>

      <div ref="scroller" class="run-body">
        <div v-show="tab === 'results'" :id="`${tabId}-panel-results`" role="tabpanel" :aria-labelledby="`${tabId}-results`" tabindex="0" class="run-panel">
          <p v-if="detail.summary?.decision?.summary" class="run-summary">{{ detail.summary.decision.summary }}</p>
          <ul v-if="kpis.length" class="run-kpis" aria-label="Key numbers, simulated">
            <li v-for="k in kpis" :key="k.key">
              <StatTile :label="k.label" :value="k.tick?.value ?? null" :format="k.tick?.format || 'decimal'" :decimals="k.tick?.decimals || 0" :suffix="k.tick?.suffix || ''" :caption="k.note || ''" compact />
            </li>
          </ul>

          <div class="run-steps">
            <BlurFade v-for="(step, i) in steps" :key="step.id" as="details" class="run-step" :open="step.open" :delay="Math.min(i, 4) * 0.04">
              <summary>
                <ChevronRight :size="16" class="run-step-chevron" aria-hidden="true" /><span>{{ step.title }}</span>
              </summary>
              <div class="run-step-body">
                <template v-if="step.chart">
                  <h3>{{ step.chartTitle }}</h3>
                  <EChart :option="step.chart" :height="step.height || 260" :label="step.chartTitle" :theme="theme" />
                </template>
                <p v-if="step.text" class="run-step-text">{{ step.text }}</p>
                <blockquote v-for="q in step.quotes || []" :key="q.text" class="run-quote">
                  “{{ q.text }}”<small>{{ q.who }}</small>
                </blockquote>
              </div>
            </BlurFade>
          </div>

          <BrainResponseSection v-if="hasBrain" :brain="extra['brain_response.json'] || null" :feed="feed" :theme="theme" />

          <LandingAnalysis :name="name" :files="detail.files || []" :feed="feed" :title="heading.title" />

          <ArtifactExplorer :name="name" :files="detail.files || []" :theme="theme" />

          <details class="ws-run-questions" :open="askOpen || undefined" @toggle="askOpen = $event.target.open"><summary><ChevronRight :size="16" class="run-step-chevron" aria-hidden="true" />Ask about this experiment</summary>
          <div class="ws-chat">
            <div v-for="(m, i) in messages" :key="i" class="ws-msg" :class="{ me: m.role === 'user' }">
              <small>{{ m.role === 'user' ? 'You' : m.who || 'MarketMirror' }}</small>{{ m.text }}
              <ol v-if="m.transcript" class="ws-run-transcript">
                <li v-for="(t, j) in m.transcript" :key="j" :class="{ mod: t.speaker === 'Moderator' }"><b>{{ t.speaker }}</b><small v-if="t.segment"> · {{ t.segment }}</small>: {{ t.text }}</li>
              </ol>
              <div v-if="m.chartKey && chartFor(m)" class="ws-box" style="margin-top: 10px">
                <EChart :option="chartFor(m)" :height="answerChartHeight(m.chartKey, mk)" :label="m.caption" :caption="m.caption" :theme="theme" />
              </div>
              <ChatArtifact v-if="m.artifact" :name="name" :file="m.artifact.file" :path="m.artifact.path || []" :title="m.artifact.title" :files="detail.files || []" :theme="theme" />
              <div v-if="m.reportFiles" class="ws-chat-report-links"><button v-for="file in m.reportFiles" :key="file" class="ws-chip" @click="openReport(file)">{{ reportTitle(file) }}</button></div>
            </div>
            <p v-if="busy" class="ws-note">Thinking…</p>
          </div>
          <p class="sr-only" role="status" aria-live="polite">{{ lastAnnouncement }}</p>

          <div class="ws-dock">
            <div v-if="showSuggest" :id="`${tabId}-suggest`" class="ws-suggest" role="listbox" aria-label="Suggested questions">
              <button
                v-for="(s, i) in suggestions"
                :key="s"
                :id="`${tabId}-suggest-${i}`"
                role="option"
                :aria-selected="i === active"
                @mousedown.prevent="ask(s)"
              >
                {{ s }}
              </button>
            </div>
            <div class="ws-composer">
              <label class="sr-only" for="ws-ask">Ask about this run</label>
              <textarea
                id="ws-ask"
                v-model="draft"
                role="combobox"
                aria-haspopup="listbox"
                :aria-expanded="showSuggest ? 'true' : 'false'"
                :aria-controls="showSuggest ? `${tabId}-suggest` : undefined"
                :aria-activedescendant="showSuggest ? `${tabId}-suggest-${Math.min(active, suggestions.length - 1)}` : undefined"
                rows="2"
                :placeholder="placeholder"
                @focus="focused = true"
                @blur="focused = false"
                @keydown="onKey"
              ></textarea>
              <div class="ws-composer-row">
                <button
                  v-for="m in modes"
                  :key="m.id"
                  class="ws-chip"
                  :aria-pressed="mode === m.id"
                  :title="m.title"
                  @click="mode = m.id"
                >
                  {{ m.label }}
                </button>
                <template v-if="mode === 'focus'">
                  <select v-model.number="groupSize" class="ws-chip" aria-label="People in the focus group"><option v-for="n in [3, 4, 5, 6, 8]" :key="n" :value="n">{{ n }} people</option></select>
                  <select v-model="groupSegment" class="ws-chip" aria-label="Segment for the focus group"><option value="">Mixed segments</option><option v-for="sg in personSegments" :key="sg" :value="sg">{{ sg }}</option></select>
                </template>
                <select v-if="mode === 'person'" v-model.number="personId" class="ws-chip" aria-label="Simulated person">
                  <option v-for="p in people" :key="p.agent_id" :value="p.agent_id">
                    {{ p.name }} · {{ p.segment || p.country }}
                  </option>
                </select>
                <label class="ws-chat-report-select">Visualize report
                  <select :value="''" aria-label="Visualize a saved report in chat" @change="openReport($event.target.value)"><option value="" disabled>Choose a saved file</option><option v-for="file in detail.files || []" :key="file" :value="file">{{ reportTitle(file) }}</option></select>
                </label>
                <InfoHint :theme="theme" label="What this answer mode does">{{ modeNote }}</InfoHint>
                <button class="ws-send" :disabled="!draft.trim() || busy" aria-label="Send" @click="ask(draft)">↑</button>
              </div>
              <span class="ws-sr-only" aria-live="polite">{{ modeAnnounce }}</span>
            </div>
          </div>
          </details>
        </div>

        <div v-if="tab !== 'results'" :id="`${tabId}-panel-${tab}`" class="run-panel" role="tabpanel" :aria-labelledby="`${tabId}-${tab}`" tabindex="0">
          <BuyerResponses v-if="tab === 'thinking'" :survey="survey" :feed="feed" :stream="stream" :index="index" @ask="askPerson" />
          <template v-else-if="tab === 'market'">
            <div class="run-toggle" role="group" aria-label="How to show the audience">
              <button type="button" :aria-pressed="audienceMode === 'map'" @click="audienceMode = 'map'"><MapIcon :size="14" aria-hidden="true" />Real world map</button>
              <button type="button" :aria-pressed="audienceMode === 'globe'" @click="audienceMode = 'globe'"><Globe2 :size="14" aria-hidden="true" />3D audience</button>
            </div>
            <template v-if="audienceMode === 'map'">
              <WorldFlowMap big :index="index" :story="story" :harvest="mapHarvest" :responses="survey?.responses || []" :theme="theme" :live="status.poll" :height="isPhone ? 260 : 520" :selected="mapPerson" @select="(id) => mapPerson = id" @profile="showMapProfile" />
              <AudiencePersonCard v-if="mapPersonRow" id="map-person-profile" tabindex="-1" :person="mapPersonRow" :answer="(survey?.responses || []).find((r) => String(r.agent_id) === mapPerson)?.answer || null" :names="personNames" />
            </template>
            <PersonaScene v-else :people="people" :activity="agentRows" :timeline="activityTimeline" :responses="survey?.responses || []" :theme="theme" :status="status.live ? status.status : ''" :checked-at="lastChecked" />
          </template>
          <PeopleExplorer v-else-if="tab === 'people'" :name="name" :theme="theme" preloaded :loading="loading" :data-for="loadedName" :config="config" :survey="survey" :stats="extra['agent_stats.json'] || null" :story="story" @ask="askPerson" />
          <RunActivity v-else-if="tab === 'activity'" :timeline="activityTimeline" :panel="extra['analyst_panel.json'] || null" :agents="agentRows" :index="savedIndex ?? null" :theme="theme" />
          <SocialFeedPlatform v-else-if="tab === 'feed' && feedReady" :name="name" :files="detail.files || []" :refresh-key="status.poll ? lastChecked : ''" />
          <p v-else-if="tab === 'feed'" class="run-none">No social posts were saved in this run.</p>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent, h, nextTick, onMounted, onBeforeUnmount, ref, useId, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ChevronRight, CloudOff, Download, FileQuestion, Globe2, LayoutDashboard, Map as MapIcon, RotateCw, TriangleAlert } from 'lucide-vue-next'
import { Button } from '../ui/button'
import EChart from './EChart.vue'
import LoadingSkeleton from './LoadingSkeleton.vue'
import { BlurFade, FxEmptyState, StatTile, VerdictBadge } from '../fx'
import ArtifactExplorer from './ArtifactExplorer.vue'
import ChatArtifact from './ChatArtifact.vue'
import BrainResponseSection from './BrainResponseSection.vue'
import LandingAnalysis from './LandingAnalysis.vue'
import { announcementFor } from '../../workspace/chatAnnounce.js'
import { brainRows } from '../../workspace/brainResponse.js'
import { modeIndexFromShortcut } from '../../workspace/runModeShortcut.js'
import { funnelRows, pricingText, reportTitle, savedReportFor } from '../../workspace/resultRouting.js'
import { hasFeed, loadProblem, queryForTab, reportDownloadFile, runCardStats, runHeading, savedStatus } from '../../workspace/runCard.js'
// each tab's view loads on first use: a skeleton while its code arrives, a plain message if it cannot load
const lazy = (loader, label) => defineAsyncComponent({
  loader, delay: 120,
  loadingComponent: { render: () => h(LoadingSkeleton, { lines: 5, label }) },
  errorComponent: { render: () => h('p', { class: 'ws-empty', role: 'alert' }, 'This view could not load. Reload the page to try again.') }
})
const PersonaScene = lazy(() => import('./PersonaScene.vue'), 'Loading the 3D audience')
const WorldFlowMap = lazy(() => import('./WorldFlowMap.vue'), 'Loading the world map')
const BuyerResponses = lazy(() => import('./BuyerResponses.vue'), 'Loading what the buyers said')
const RunActivity = lazy(() => import('./RunActivity.vue'), 'Loading the recorded activity')
const AudiencePersonCard = lazy(() => import('./AudiencePersonCard.vue'), 'Loading the person')
const PeopleExplorer = lazy(() => import('./PeopleExplorer.vue'), 'Loading the simulated people')
const SocialFeedPlatform = lazy(() => import('./SocialFeedPlatform.vue'), 'Loading the social feed')
import { api, download, openHtml } from '../../workspace/api.js'
import InfoHint from './InfoHint.vue'
import {
  answerChartHeight, barsHeight, creativesOption, decisionText, intentOption, localAnswer, objectionsOption, palette, peopleOption, peopleRows, segmentsOption, showsIntentStep
} from '../../workspace/charts.js'

const props = defineProps({ name: { type: String, required: true }, theme: { type: String, default: 'light' } })

const detail = ref(null), loading = ref(true), error = ref(''), problem = ref('')
// the run the loaded files below belong to; it lags `name` while a new run loads
const loadedName = ref('')
const survey = ref(null), feed = ref(null), config = ref(null), story = ref(null), stream = ref(null)
const extra = ref({})
const tab = ref('results'), tabId = useId()
const tabs = [{ id: 'results', label: 'Results' }, { id: 'market', label: 'Audience & world' }, { id: 'people', label: 'People' }, { id: 'thinking', label: 'Buyer responses' }, { id: 'activity', label: 'Activity' }, { id: 'feed', label: 'Social feed' }]
const route = useRoute(), router = useRouter()
// the selected tab lives in the URL (?view=), so a link or a reload opens the same tab
watch(() => route.query.view, value => {
  tab.value = tabs.some(item => item.id === value) ? value : 'results'
}, { immediate: true })
function selectTab(id) {
  if (tab.value === id) return
  tab.value = id
  router.replace({ query: queryForTab(route.query, id) }).catch(() => {})
}
// on a phone the tab row scrolls sideways: keep the selected tab fully in view without moving the page
watch(() => [tab.value, !!detail.value], ([id]) => nextTick(() => {
  const el = document.getElementById(`${tabId}-${id}`), row = el?.parentElement
  if (!el || !row || row.scrollWidth <= row.clientWidth) return
  const left = el.getBoundingClientRect().left - row.getBoundingClientRect().left + row.scrollLeft, right = left + el.offsetWidth, pad = 16
  if (left - pad < row.scrollLeft) row.scrollLeft = Math.max(0, left - pad)
  else if (right + pad > row.scrollLeft + row.clientWidth) row.scrollLeft = right + pad - row.clientWidth
}), { immediate: true })
const messages = ref([]), draft = ref(''), busy = ref(false), focused = ref(false), active = ref(0)
// the only text in the chat's live region: one short line per new message, never a transcript.
// A role=status region speaks only when its text changes, so every other message ends in a
// no-break space: two identical replies in a row still differ and are both spoken.
const lastAnnouncement = computed(() => {
  const said = announcementFor(messages.value[messages.value.length - 1])
  return said && messages.value.length % 2 === 0 ? `${said} ` : said
})
const mode = ref('run'), personId = ref(null), scroller = ref(null)
const modes = [
  { id: 'run', label: 'From the results', title: 'Answers from the saved files; no model call' },
  { id: 'person', label: 'Ask a person', title: 'One model call to your provider' },
  { id: 'report', label: 'Report agent', title: 'One or more model calls to your provider' },
  { id: 'focus', label: 'Focus group', title: 'About 4 model calls per person per question' }
]
const groupSize = ref(5), groupSegment = ref(''), askOpen = ref(false), modeAnnounce = ref('')
const downloading = ref(false), opening = ref(false)

const storeKey = computed(() => `mm-chat-${props.name}`)

let loadTicket = 0, refreshTimer, refreshInFlight = false, ticks = 0
const lastChecked = ref('')
const FILES = ['survey.json', 'feed_test.json', 'config.json', 'feed_story.json', 'thought_stream.json', 'pitch.json', 'analyst_panel.json', 'timeline.json', 'agent_stats.json', 'brain_response.json']
// quiet: a background refresh that keeps the page as it is. force: run even while a refresh is in flight (Try again);
// the newer load wins because each load takes a ticket
async function load(quiet = false, force = false) {
  if (quiet && refreshInFlight && !force) return
  const ticket = ++loadTicket, runName = props.name
  refreshInFlight = true
  if (!quiet) loading.value = true
  try {
    const nextDetail = await api(`/api/runs/${encodeURIComponent(runName)}`)
    const has = new Set(nextDetail.files || [])
    const nextFiles = {}, failures = []
    await Promise.all(FILES.map(async f => {
      if (!has.has(f)) return
      try { nextFiles[f] = await api(`/api/runs/${encodeURIComponent(runName)}/files/${f}`) }
      catch (e) { failures.push(`${f}: ${e.message}`) }
    }))
    if (ticket !== loadTicket) return
    detail.value = nextDetail
    problem.value = ''
    for (const [file, target] of [['survey.json', survey], ['feed_test.json', feed], ['config.json', config], ['feed_story.json', story], ['thought_stream.json', stream]]) {
      if (Object.hasOwn(nextFiles, file)) target.value = nextFiles[file]
      else if (!quiet || !has.has(file)) target.value = null
    }
    const extras = { ...(quiet ? extra.value : {}) }
    for (const f of ['pitch.json', 'analyst_panel.json', 'timeline.json', 'agent_stats.json', 'brain_response.json']) {
      if (Object.hasOwn(nextFiles, f)) extras[f] = nextFiles[f]
      else if (!has.has(f)) delete extras[f]
    }
    extra.value = extras
    loadedName.value = runName
    error.value = failures.length ? `Some saved results could not load: ${failures.join('; ')}` : ''
    lastChecked.value = new Date().toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    if (!quiet) {
      try { const saved = JSON.parse(localStorage.getItem(storeKey.value) || '[]'); messages.value = Array.isArray(saved) ? saved : [] } catch { messages.value = [] }
      personId.value = people.value[0]?.agent_id ?? null
      // arriving from a person card's "Ask" link: open the Person chat with them selected; nothing is sent
      const ask = route.query.ask
      const target = ask !== undefined && people.value.find((p) => String(p.agent_id) === String(ask))
      if (target) {
        mode.value = 'person'
        personId.value = target.agent_id
        askOpen.value = true
        nextTick(() => document.getElementById('ws-ask')?.focus())
      }
    }
  } catch (e) {
    if (ticket !== loadTicket) return
    // a refresh that fails keeps the saved run on screen and says so above the tabs
    error.value = detail.value ? `Could not refresh this run: ${e.message}` : e.message
    problem.value = loadProblem(e.message)
    if (!quiet) detail.value = null
  } finally {
    if (ticket === loadTicket) { loading.value = false; refreshInFlight = false }
  }
}
watch(() => props.name, () => load(), { immediate: true })
// a run that is running or has not recorded its finish refreshes every 8 seconds; a finished one checks about once a
// minute in case it restarts
function refreshVisibleRun() {
  if (document.hidden || !detail.value) return
  ticks++
  if (status.value.poll || ticks % 8 === 0) load(true)
}
// a run left unfinished long ago polls slowly, so check it again whenever the tab comes back
function onVisible() { if (!document.hidden && detail.value && (status.value.poll || status.value.unfinished)) load(true) }
function onModeKey(e) {
  const index = modeIndexFromShortcut(e, tab.value)
  if (index < 0) return
  e.preventDefault()
  mode.value = modes[index].id
  askOpen.value = true
  // clear first, then set on the next tick, so pressing the same shortcut again still changes the live region
  modeAnnounce.value = ''
  nextTick(() => { modeAnnounce.value = `Chat mode: ${modes[index].label}` })
}
// a shorter map on phones, as in the chat card, so the page below stays in reach
const phoneQuery = typeof matchMedia === 'function' ? matchMedia('(max-width: 600px)') : null
const isPhone = ref(!!phoneQuery?.matches)
const onPhoneChange = (e) => { isPhone.value = e.matches }
onMounted(() => {
  refreshTimer = setInterval(refreshVisibleRun, 8000)
  document.addEventListener('visibilitychange', onVisible)
  document.addEventListener('keydown', onModeKey)
  phoneQuery?.addEventListener?.('change', onPhoneChange)
})
onBeforeUnmount(() => {
  phoneQuery?.removeEventListener?.('change', onPhoneChange)
  document.removeEventListener('keydown', onModeKey)
  alive = false
  loadTicket++
  clearInterval(refreshTimer)
  document.removeEventListener('visibilitychange', onVisible)
})
watch(messages, (v) => {
  try {
    localStorage.setItem(storeKey.value, JSON.stringify(v.slice(-60)))
  } catch {
    /* private mode: chat still works for this page */
  }
}, { deep: true })

const mk = computed(() => detail.value?.summary?.marketing || null)
// config.json's persona_index when the run saved config.json; undefined when it did not (then the summary counts)
const savedIndex = computed(() => (config.value ? (Array.isArray(config.value.persona_index) ? config.value.persona_index : []) : undefined))
const index = computed(() => savedIndex.value || [])
const people = computed(() => index.value.filter((r) => (r.kind || 'persona') === 'persona'))
const heading = computed(() => runHeading(detail.value))
const status = computed(() => savedStatus(detail.value))
const savedText = computed(() => {
  const at = status.value.savedAt
  if (!at) return ''
  return `Saved ${at.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}`
})
const downloadFile = computed(() => reportDownloadFile(detail.value?.files))
const feedReady = computed(() => hasFeed(detail.value?.files))
const audienceMode = ref('map'), mapPerson = ref(''), mapHarvest = ref(null)
// what people thought and wrote at each step, harvested from the saved files by the backend (no model call)
let harvestFor = ''
watch(() => [tab.value, props.name], async () => {
  if (tab.value !== 'market' || harvestFor === props.name) return
  harvestFor = props.name
  try { const h = await api(`/api/runs/${encodeURIComponent(props.name)}/thoughts`); mapHarvest.value = h && Array.isArray(h.entries) ? h : { entries: [] } } catch { mapHarvest.value = { entries: [] } }
}, { immediate: true })
// "Ask this person" from Buyer responses (an id) or the People tab ({ id }): the Person chat opens with them
// selected, as the ?ask= link does. Nothing is sent; the composer says it costs one model call and waits for send.
function askPerson(arg) {
  const id = arg && typeof arg === 'object' ? arg.id : arg
  const target = people.value.find((p) => String(p.agent_id) === String(id))
  if (!target) return
  mode.value = 'person'
  personId.value = target.agent_id
  askOpen.value = true
  selectTab('results')
  // scroll only the run body (scrollIntoView would also move the page), then focus the composer
  nextTick(() => {
    const box = document.getElementById('ws-ask')
    // the run body scrolls on wide screens; on a phone the page itself scrolls
    const panel = [scroller.value, scroller.value?.parentElement].find((el) => el && el.scrollHeight > el.clientHeight + 1)
    if (box && panel) panel.scrollTop += box.getBoundingClientRect().top - panel.getBoundingClientRect().top - panel.clientHeight / 2
    box?.focus({ preventScroll: true })
  })
}
// "Full profile" on the map: bring the card into view and move keyboard focus to it, so the next Tab starts there
function showMapProfile() {
  nextTick(() => {
    const card = document.getElementById('map-person-profile')
    if (!card) return
    const reduce = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    card.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' })
    card.focus({ preventScroll: true })
  })
}
const mapPersonRow = computed(() => people.value.find((p) => String(p.agent_id) === mapPerson.value) || null)
const personNames = computed(() => Object.fromEntries(index.value.map((p) => [String(p.agent_id), p.name])))
const decision = computed(() => detail.value?.summary?.decision?.decision || detail.value?.decision || '')
const runData = computed(() => ({ summary: detail.value?.summary, feed: feed.value, index: index.value }))

function barChart(rows, labelKey, metric, metricLabel) {
  if (!Array.isArray(rows)) return null
  rows = rows.filter((r) => r && Number.isFinite(r[metric]))
  if (!rows.length) return null
  const p = palette()
  return { tooltip: { trigger: 'axis', confine: true }, grid: { left: 8, right: 24, top: 14, bottom: 44, containLabel: true }, xAxis: { type: 'value', name: metricLabel, nameLocation: 'middle', nameGap: 30, nameTextStyle: { color: p.muted }, axisLabel: { color: p.muted }, splitLine: { lineStyle: { color: p.line } } }, yAxis: { type: 'category', data: rows.map((r, i) => r[labelKey] ?? r.segment ?? r.country ?? `Round ${r.round_num ?? i + 1}`).reverse(), axisLabel: { color: p.text, width: 155, overflow: 'truncate' } }, series: [{ name: metricLabel, type: 'bar', data: rows.map((r) => r[metric]).reverse(), itemStyle: { color: p.data, borderRadius: [0, 4, 4, 0] }, barMaxWidth: 18 }] }
}
function pricingChart(pricing) {
  const rows = pricing?.by_segment
  if (!Array.isArray(rows) || !rows.some(r => Number.isFinite(r.cheap))) return null
  const p = palette(), currency = survey.value?.currency || 'saved currency units'
  return { tooltip: { trigger: 'axis', confine: true }, legend: { textStyle: { color: p.muted } }, grid: { left: 8, right: 24, top: 40, bottom: 44, containLabel: true }, xAxis: { type: 'value', name: currency, nameLocation: 'middle', nameGap: 30, axisLabel: { color: p.muted }, splitLine: { lineStyle: { color: p.line } } }, yAxis: { type: 'category', data: rows.map(r => r.key).reverse(), axisLabel: { color: p.text, width: 145, overflow: 'truncate' } }, series: [['cheap', 'Cheap'], ['expensive', 'Expensive'], ['too_expensive', 'Too expensive']].map(([key, name], i) => ({ name, type: 'bar', data: rows.map(r => Number.isFinite(r[key]) ? Number(r[key].toFixed(2)) : null).reverse(), itemStyle: { color: p.series[i], borderRadius: [0, 3, 3, 0] }, barMaxWidth: 12 })) }
}
const agentRows = computed(() => { const data = extra.value['agent_stats.json']; return Array.isArray(data) ? data : Array.isArray(data?.agents) ? data.agents : [] })
const hasBrain = computed(() => brainRows(extra.value['brain_response.json'], feed.value).length > 0)

// the same numbers as the run card in the chat: people (or accounts), segments, would buy, maybe, would not
const stats = computed(() => runCardStats(detail.value, { index: savedIndex.value }))
const kpis = computed(() => stats.value.numbers)

const steps = computed(() => {
  if (!detail.value) return []
  const t = props.theme // eslint-disable-line no-unused-vars -- options read theme colours
  const a = stats.value.audience
  const fmt = (n) => Number(n).toLocaleString()
  const places = peopleRows(index.value).length
  const first = a.people
    ? { id: 'people', title: `${fmt(a.people)} simulated people created`, chart: peopleOption(index.value), chartTitle: 'People by country', height: barsHeight(places, { min: 220 }), open: true,
        text: a.accounts ? `The social rounds also had ${fmt(a.accounts)} accounts (brand, communities and other entities). They post and reply but are not buyers.` : '' }
    : a.people === 0
      ? { id: 'people', title: a.accounts ? `${fmt(a.accounts)} accounts, no simulated buyers` : 'No simulated people saved', open: true,
          text: 'This run was made from a seed document alone, so its social rounds have accounts (brand, communities and other entities) and no invented buyers. People, Buyer responses and the purchase numbers stay empty.' }
      : { id: 'people', title: a.agents ? `${fmt(a.agents)} agents in the social run` : 'Who took part was not saved', open: true, text: 'People and accounts are counted together: this run saved no people list.' }
  const out = [first]
  if (feed.value) out.push({ id: 'feed', title: 'Ads scrolled in realistic feeds', chart: creativesOption(feed.value), chartTitle: 'Expected click-through per ad', open: true })
  if (mk.value) {
    const intent = intentOption(mk.value)
    if (showsIntentStep(mk.value, intent)) out.push({ id: 'intent', title: 'Buyer survey answered', chart: intent, chartTitle: 'Purchase intent', open: true })
    const seg = segmentsOption(mk.value)
    if (seg) out.push({ id: 'segments', title: 'Which audience to target', chart: seg, chartTitle: 'Would convert by segment', height: barsHeight(mk.value.by_segment.length), text: mk.value.segment_shrink?.note, open: true })
    const obj = objectionsOption(mk.value)
    if (obj) out.push({ id: 'objections', title: 'Why people said no', chart: obj, chartTitle: 'Objections', height: barsHeight((mk.value.objections || []).length, { min: 220 }), quotes: (mk.value.objections || []).slice(0, 2).flatMap((o) => (o.examples || []).slice(0, 1).map((ex) => ({ text: ex.text, who: `${ex.name} · ${ex.segment}` }))), open: false })
  }
  for (const [key, title, field] of [['by_country', 'Purchase intent by country', 'key'], ['by_community', 'Purchase intent by community', 'key'], ['by_age', 'Purchase intent by age', 'key']]) {
    const rows = mk.value?.[key] || []
    const chart = barChart(rows, field, 'convert_yes', 'Would convert (%)')
    if (chart) out.push({ id: key, title, chart, chartTitle: title, height: barsHeight(rows.length), open: false })
  }
  const funnelData = funnelRows(mk.value?.funnel)
  const funnel = barChart(funnelData, 'label', 'n', 'Simulated people (count)')
  if (funnel) out.push({ id: 'funnel', title: 'Simulated buyer funnel', chart: funnel, chartTitle: 'Simulated buyer funnel', height: barsHeight((funnelData || []).length), open: false })
  const pricing = mk.value?.pricing
  if (pricing) out.push({ id: 'pricing', title: 'What buyers would pay', text: pricingText(pricing, survey.value?.currency), chart: pricingChart(pricing), chartTitle: 'Median price thresholds by segment', height: barsHeight((pricing.by_segment || []).length * 2), open: false })
  const pitch = extra.value['pitch.json']
  if (pitch) out.push({ id: 'pitch', title: 'Sales pitch rehearsal', chart: barChart(pitch.by_segment || [], 'segment', 'yes', 'Yes (%)'), chartTitle: 'Pitch acceptance by audience', height: barsHeight((pitch.by_segment || []).length), text: `${pitch.answered ?? 'Not recorded'} simulated answers. Open the pitch report below for objections, replies and fixes.`, open: false })
  return out
})

const activityTimeline = computed(() => Array.isArray(extra.value['timeline.json']) ? extra.value['timeline.json'] : [])

const suggestions = computed(() => {
  const base = ['Which audience should we target?', 'Why did people say no?', 'Show pricing', 'Show analyst panel', 'Show all reports']
  const q = draft.value.trim().toLowerCase()
  return (q ? base.filter((s) => s.toLowerCase().includes(q)) : base).slice(0, 5)
})
const showSuggest = computed(() => focused.value && mode.value === 'run' && suggestions.value.length > 0 && !busy.value)
const placeholder = computed(() => ({ run: 'Ask about results, or show pricing, analyst panel, action plan…', person: 'Ask this simulated person anything…', report: 'Ask the report agent about this run…', focus: 'One discussion question per line (Shift Enter for a new line)…' })[mode.value])
const personSegments = computed(() => [...new Set(people.value.map((p) => p.segment).filter(Boolean))])
const modeNote = computed(() => ({
  run: 'Explore saved results and visualize any report here. No model call.',
  person: 'Sends one model call to your configured provider. The reply is written by a model playing this invented person.',
  report: 'Sends one or more model calls to your configured provider. Needs the simulation on this backend.',
  focus: 'Sends about 4 model calls per person per question to your configured provider, then shows the transcript. Simulated.'
})[mode.value])

function chartFor(m) {
  const map = { segments: segmentsOption, objections: objectionsOption, intent: intentOption, decision: intentOption }
  if (m.chartKey === 'creatives') return creativesOption(feed.value)
  if (m.chartKey === 'people') return peopleOption(index.value)
  if (m.chartKey === 'pricing') return pricingChart(mk.value?.pricing)
  if (m.chartKey === 'funnel') return barChart(funnelRows(mk.value?.funnel), 'label', 'n', 'Simulated people (count)')
  if (['by_country', 'by_community', 'by_age'].includes(m.chartKey)) return barChart(mk.value?.[m.chartKey], 'key', 'convert_yes', 'Would convert (%)')
  return map[m.chartKey] ? map[m.chartKey](mk.value) : null
}

function onTabKey(event) {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const i = tabs.findIndex(t => t.id === tab.value)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (i + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length
  selectTab(tabs[next].id)
  nextTick(() => document.getElementById(`${tabId}-${tabs[next].id}`)?.focus({ preventScroll: true }))
}
function openReport(file) {
  if (!file || busy.value || !(detail.value?.files || []).includes(file)) return
  mode.value = 'run'
  ask(`Show ${file}`)
}

function onKey(e) {
  if (e.isComposing || e.keyCode === 229) return // Enter confirms an IME composition, it does not send
  if (showSuggest.value && ['ArrowDown', 'ArrowUp'].includes(e.key)) {
    e.preventDefault()
    const n = suggestions.value.length
    active.value = (active.value + (e.key === 'ArrowDown' ? 1 : n - 1)) % n
  } else if (e.key === 'Escape') {
    focused.value = false
  } else if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    ask(showSuggest.value && !draft.value.trim() ? suggestions.value[active.value] : draft.value)
  }
}

async function ask(text) {
  text = (text || '').trim()
  if (!text || busy.value) return
  draft.value = ''
  messages.value.push({ role: 'user', text })
  busy.value = true
  try {
    if (mode.value === 'run') {
      const request = text.toLowerCase()
      if (/\b(all reports|all files|everything|list reports|list files)\b/.test(request)) {
        const files = detail.value.files || []
        messages.value.push({ role: 'assistant', text: `${files.length} saved reports and evidence files. Choose one to read and visualize it in this chat.`, reportFiles: files })
        return
      }
      const artifact = savedReportFor(text, detail.value.files, detail.value.summary)
      if (artifact) {
        const key = artifact.path?.at(-1)
        messages.value.push({ role: 'assistant', text: `${artifact.title}, from the saved run.`, artifact, chartKey: ['pricing', 'funnel', 'by_country', 'by_community', 'by_age'].includes(key) ? key : undefined, caption: artifact.title })
        return
      }
      const local = localAnswer(text, runData.value)
      messages.value.push(local
        ? { role: 'assistant', text: local.text, chartKey: local.chartKey, caption: local.caption }
        : { role: 'assistant', text: 'I could not match that question to a saved result. Choose any report below to read its full contents here, or use the report agent for a model-generated answer.', reportFiles: detail.value.files || [] })
    } else if (mode.value === 'person') {
      const sid = detail.value.simulation_id
      const pid = personId.value // the picker can change while the request waits
      const history = messages.value.filter((m) => m.who && m.agent === pid).slice(-6).map((m) => ({ role: m.role === 'user' ? 'user' : 'person', text: m.text }))
      if (pid == null || !sid) throw new Error('This run has no available simulated person to ask.')
      const r = await api('/api/simulation/ask', { method: 'POST', body: { simulation_id: sid, agent_id: pid, message: text, history } })
      messages.value.push({ role: 'assistant', who: `${r.name} (${r.segment || 'no segment'})`, agent: pid, simulated: true, text: r.reply })
    } else if (mode.value === 'focus') {
      await runFocusGroup(text)
    } else {
      const sid = detail.value.simulation_id
      const chat_history = messages.value.slice(-8).map((m) => ({ role: m.role === 'user' ? 'user' : 'assistant', content: m.text }))
      const r = await api('/api/report/chat', { method: 'POST', body: { simulation_id: sid, message: text, chat_history } })
      messages.value.push({ role: 'assistant', who: 'Report agent', simulated: true, text: r.response || r.answer || JSON.stringify(r) })
    }
  } catch (e) {
    messages.value.push({ role: 'assistant', text: `Could not answer: ${e.message}` })
  } finally {
    busy.value = false
    active.value = 0
    await nextTick()
    scroller.value && scroller.value.scrollTo({ top: scroller.value.scrollHeight, behavior: 'smooth' })
  }
}

let alive = true
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
async function runFocusGroup(text) {
  const sid = detail.value?.simulation_id
  if (!sid) throw new Error('This run has no simulation on this backend, so a focus group cannot start.')
  const guide = text.split('\n').map((q) => q.trim()).filter(Boolean).slice(0, 8)
  const started = await api('/api/simulation/focus-group', { method: 'POST', body: { simulation_id: sid, guide, people: groupSize.value, segment: groupSegment.value || undefined } })
  let completed = false
  for (let i = 0; i < 400 && alive; i++) {
    await sleep(3000)
    const t = await api('/api/simulation/market-task/status', { method: 'POST', body: { task_id: started.task_id } })
    if (t.status === 'failed') throw new Error(t.error || 'the focus group failed')
    if (t.status === 'completed') {
      completed = true
      break
    }
  }
  // focus_group.json is shared by every group on this simulation, so read it only after this task finished
  if (!completed) throw new Error('the focus group did not finish here; open the run again later to see its result')
  const res = await api(`/api/simulation/${encodeURIComponent(sid)}/focus-group`)
  const parts = (res.participants || []).map((p) => `${p.id} (${p.segment || 'no segment'}): ${p.pre} → ${p.post}`)
  const themes = (res.themes || []).map((t) => `• ${t.title} (${t.tone})`).join('\n')
  messages.value.push({
    role: 'assistant', who: `Focus group of ${parts.length} people`, simulated: true,
    text: [`Private verdict before → after the discussion:\n${parts.join('\n')}`, res.shift?.note || '', themes ? `Themes:\n${themes}` : ''].filter(Boolean).join('\n\n'),
    transcript: (res.transcript || []).slice(0, 120)
  })
}

async function fetchFile(f) {
  downloading.value = true
  try {
    await download(props.name, f)
  } catch (e) {
    error.value = `Could not download ${f}: ${e.message}`
  } finally {
    downloading.value = false
  }
}
async function openDashboard() {
  opening.value = true
  try {
    await openHtml(props.name, 'dashboard.html')
  } catch (e) {
    error.value = `Could not open the dashboard: ${e.message}`
  } finally {
    opening.value = false
  }
}
</script>

<style scoped>
.run-page { --run-pad: 28px; display: flex; flex-direction: column; height: 100%; min-height: 0; min-width: 0; overflow: hidden; }
.run-state { padding: 28px var(--run-pad); overflow-y: auto; }
.run-empty { max-width: 560px; margin: 6vh auto 0; overflow-wrap: anywhere; }
.run-empty :deep(.fx-empty__actions) > * { color: var(--text); text-decoration: none; }
.run-empty :deep(.fx-empty__actions svg) { color: var(--muted); }
.run-verdict { display: inline-flex; }

.run-head { flex-shrink: 0; display: flex; align-items: flex-start; justify-content: space-between; gap: 12px 20px; padding: 20px var(--run-pad) 0; min-width: 0; }
.run-head-text { min-width: 0; flex: 1 1 auto; }
.run-head h1 { margin: 0; font-size: 22px; font-weight: 600; line-height: 1.35; letter-spacing: -.3px; color: var(--text); overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow-wrap: anywhere; max-width: 72ch; }
.run-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; margin: 8px 0 0; font-size: 12.5px; color: var(--muted); }
.run-meta .dw-decision { font-size: 12px; line-height: 1.6; padding: 1px 10px; }
.run-meta .dw-decision b { font-weight: 700; }
.run-meta-item { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.run-meta code { font-size: 12px; color: var(--text); background: var(--panel-2); border-radius: 6px; padding: 1px 6px; max-width: 26ch; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.run-meta i { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); }
.run-live { color: var(--text); }
.run-live i { background: var(--yes); }
.run-stale i { background: transparent; border: 1.5px solid var(--muted); }
.run-actions { display: flex; flex-wrap: wrap; gap: 8px; flex-shrink: 0; }
.run-actions > *, .run-empty :deep(.fx-empty__actions) > * { font-size: 13px; }
.run-actions :deep(svg) { color: var(--muted); }

.run-alert { flex-shrink: 0; display: flex; align-items: center; flex-wrap: wrap; gap: 8px 10px; margin: 14px var(--run-pad) 0; padding: 10px 12px; border: 1px solid color-mix(in srgb, var(--no) 40%, var(--line)); border-radius: 12px; background: color-mix(in srgb, var(--no) 7%, var(--panel)); color: var(--text); font-size: 13px; line-height: 1.5; }
.run-alert > svg { color: var(--no); flex-shrink: 0; }
.run-alert > span { flex: 1 1 240px; min-width: 0; overflow-wrap: anywhere; }

/* line tabs, the same look as the run card in the chat; the text lines up with the heading above */
.run-tabs { flex-shrink: 0; display: flex; flex-wrap: nowrap; gap: 22px; margin-top: 16px; padding: 0 var(--run-pad); border-bottom: 1px solid var(--line); overflow-x: auto; scrollbar-width: none; overscroll-behavior-x: contain; }
.run-tabs::-webkit-scrollbar { display: none; }
.run-tabs [role='tab'] { position: relative; flex: 0 0 auto; min-height: 44px; padding: 0; border: 0; background: none; color: var(--muted); font: inherit; font-size: 13px; font-weight: 500; white-space: nowrap; cursor: pointer; }
.run-tabs [role='tab']:hover { color: var(--text); }
.run-tabs [role='tab'][aria-selected='true'] { color: var(--text); font-weight: 600; }
.run-tabs [role='tab'][aria-selected='true']::after { content: ''; position: absolute; left: 0; right: 0; bottom: -1px; height: 2px; border-radius: 2px; background: var(--accent); }

.run-body { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
.run-panel { padding: 22px var(--run-pad) 36px; min-width: 0; }
.run-none { margin: 0; padding: 24px; border: 1px dashed var(--line); border-radius: 12px; color: var(--muted); font-size: 13px; text-align: center; }
.run-summary { margin: 0 0 14px; max-width: 760px; font-size: 15px; line-height: 1.6; color: var(--text); }
.run-kpis { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; max-width: 920px; }
.run-kpis li { display: grid; min-width: 0; }
.run-kpis :deep(.fx-stat__value) { font-variant-numeric: tabular-nums; white-space: nowrap; }

/* one column of sections; open ones show their chart, closed ones are a single row */
.run-steps { display: grid; gap: 10px; margin-top: 20px; }
.run-step { border: 1px solid var(--line); border-radius: 12px; background: var(--panel); min-width: 0; overflow: hidden; }
.run-step > summary, .ws-run-questions > summary { display: flex; align-items: center; gap: 8px; min-height: 48px; padding: 0 16px; font-size: 14px; font-weight: 600; list-style: none; cursor: pointer; }
.run-step > summary::-webkit-details-marker, .ws-run-questions > summary::-webkit-details-marker { display: none; }
.run-step-chevron { flex-shrink: 0; color: var(--muted); transition: transform .15s; }
details[open] > summary > .run-step-chevron { transform: rotate(90deg); }
.run-step-body { padding: 0 16px 16px; }
.run-step-body h3 { margin: 0 0 8px; font-size: 12px; font-weight: 500; color: var(--muted); }
.run-step-text { margin: 8px 0 0; font-size: 13px; line-height: 1.6; color: var(--muted); max-width: 80ch; }
.run-quote { margin: 10px 0 0; padding: 4px 0 4px 12px; border-left: 2px solid var(--line); font-size: 13px; line-height: 1.6; }
.run-quote small { display: block; margin-top: 2px; color: var(--muted); font-size: 12px; }
.run-panel > :deep(.ws-brain), .run-panel > :deep(.la), .run-panel > :deep(.artifact-explorer) { margin-top: 24px; }

.ws-run-questions { margin-top: 24px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel); }
.ws-run-questions > .ws-chat, .ws-run-questions > .ws-dock { padding: 0 16px; }
.ws-run-questions .ws-dock { position: static; padding-bottom: 16px; background: none; margin-top: 8px; }
.ws-run-questions .ws-composer { margin-top: 12px; }
.ws-run-questions .ws-note { font-size: 12px; line-height: 1.6; }
.ws-chat-report-links { display: flex; gap: 7px; flex-wrap: wrap; margin-top: 12px; }
.ws-chat-report-select { display: flex; gap: 6px; align-items: center; font-size: 12px; color: var(--muted); max-width: 100%; }
.ws-chat-report-select select { max-width: 180px; border: 1px solid var(--line); border-radius: 8px; background: var(--panel); color: var(--text); padding: 5px; font-size: 12px; }

/* a two-option switch inside a tab (map or 3D), the same segmented look as the feed's posts / ads switch */
.run-toggle { display: inline-flex; gap: 2px; padding: 3px; margin: 0 0 14px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel-2); }
.run-toggle button { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; padding: 0 12px; border: 0; border-radius: 7px; background: none; color: var(--muted); font: inherit; font-size: 12.5px; cursor: pointer; }
.run-toggle button[aria-pressed='true'] { background: var(--panel); color: var(--text); font-weight: 600; box-shadow: 0 1px 2px rgb(0 0 0 / 8%); }
.run-panel :deep(.persona-viewport) { height: clamp(330px, 55vh, 600px); }

@media (max-width: 760px) {
  /* on a phone the whole page scrolls, so the title and actions move away and the tabs stay at the top */
  .run-page { --run-pad: 16px; overflow-y: auto; overscroll-behavior: contain; }
  .run-body { flex: none; overflow: visible; }
  .run-tabs { position: sticky; top: 0; z-index: 3; background: var(--panel); }
  .run-head { flex-direction: column; padding-top: 16px; }
  .run-head h1 { font-size: 18px; }
  .run-actions { width: 100%; }
  .run-actions > * { flex: 1 1 0; min-height: 44px; }
  .run-tabs { gap: 18px; margin-top: 12px; }
  .run-panel { padding-top: 18px; }
  .run-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .run-toggle button { min-height: 40px; }
}
@media (pointer: coarse) { .run-step > summary, .ws-run-questions > summary { min-height: 52px; } }
@media (prefers-reduced-motion: reduce) { .run-step-chevron { transition: none; } }
/* the shared ring, drawn inside where the tab row and cards clip their edges */
.run-tabs [role='tab']:focus-visible { outline-offset: -2px; border-radius: 6px; }
.run-panel:focus-visible { outline-offset: -2px; }
.run-step > summary:focus-visible, .ws-run-questions > summary:focus-visible { outline-offset: -2px; border-radius: 12px; }
</style>
