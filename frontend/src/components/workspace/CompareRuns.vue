<template>
  <div class="compare" :class="{ embedded }">
    <header v-if="!embedded" class="compare-head">
      <div class="compare-title-row"><h1><GitCompare :size="20" aria-hidden="true" />Compare experiments</h1><InfoHint label="How to read this comparison">Two saved runs side by side. Every number is simulated: read which way a difference points, not its size.</InfoHint></div>
    </header>

    <div v-if="runList.length" class="compare-pick">
      <label v-for="side in ['a', 'b']" :key="side">
        <span>Experiment {{ side.toUpperCase() }}</span>
        <select :value="picks[side]" :aria-label="`Experiment ${side.toUpperCase()}`" @change="choose(side, $event.target.value)">
          <option value="">Choose a run…</option>
          <option v-for="r in runList" :key="r.name" :value="r.name" :title="r.title || r.name" :disabled="r.name === picks[side === 'a' ? 'b' : 'a']">{{ r.title || r.name }}{{ r.name === picks[side === 'a' ? 'b' : 'a'] ? ` (Experiment ${side === 'a' ? 'B' : 'A'})` : '' }}</option>
        </select>
      </label>
      <Button type="button" variant="outline" size="icon" class="compare-swap" aria-label="Swap A and B" title="Swap A and B" :disabled="!picks.a || !picks.b" @click="swap"><ArrowLeftRight :size="16" aria-hidden="true" /></Button>
      <Button type="button" variant="outline" size="sm" class="compare-refresh" :disabled="!picks.a || !picks.b || loading" @click="reload"><RefreshCw :size="14" aria-hidden="true" />Refresh</Button>
    </div>

    <LoadingSkeleton v-if="listState === 'loading' && !picks.a && !picks.b" variant="cards" :lines="3" label="Loading saved experiments" />
    <div v-else-if="listState === 'error' && !picks.a && !picks.b" class="compare-alert" role="alert">
      <CircleAlert :size="18" aria-hidden="true" />
      <div><strong>Couldn’t load your experiments</strong><p>{{ listError || checkError || 'The list of saved runs did not load. Your runs are still saved.' }}</p></div>
      <Button variant="outline" size="sm" :disabled="checking" @click="retryList"><RefreshCw :size="14" aria-hidden="true" />Retry</Button>
    </div>
    <FxEmptyState v-else-if="listState === 'empty' && !picks.a && !picks.b" class="compare-fx-empty" :icon="GitCompare" :heading-level="embedded ? 3 : 2" :compact="embedded" title="No saved experiments yet" description="Run a market test from the chat. Once two runs are saved you can compare them here.">
      <!-- [chat-inline] inside the chat, "Plan a test" fills the message box instead of opening a new chat -->
      <Button v-if="nav" size="sm" type="button" @click="nav.draft(planPrompt)">Plan a test</Button>
      <Button v-else as-child size="sm"><RouterLink :to="{ path: '/', query: { prompt: planPrompt } }">Plan a test in chat</RouterLink></Button>
    </FxEmptyState>
    <div v-else-if="same" role="status">
      <FxEmptyState class="compare-fx-empty" :icon="GitCompare" :heading-level="embedded ? 3 : 2" compact :pattern="false" title="Choose two different runs" description="Experiment A and B are the same run, so every gap would be zero." />
    </div>
    <LoadingSkeleton v-else-if="loading" variant="cards" :lines="6" label="Loading both experiments" />
    <div v-else-if="loadError" class="compare-alert" role="alert">
      <CircleAlert :size="18" aria-hidden="true" />
      <div><strong>Couldn’t open one of the runs</strong><p>{{ loadError }}</p></div>
      <Button variant="outline" size="sm" @click="reload"><RefreshCw :size="14" aria-hidden="true" />Retry</Button>
    </div>
    <template v-else-if="A && B">
      <p v-if="verdict" class="compare-verdict"><Scale :size="15" aria-hidden="true" /><span>{{ verdict }}</span><InfoHint v-if="gapNote" label="How big the gap is">{{ gapNote }}</InfoHint></p>
      <div class="compare-table-wrap">
        <Table class="compare-table">
          <TableCaption class="sr-only">Every measure for both runs, simulated</TableCaption>
          <colgroup><col class="compare-col-measure" /><col /><col /></colgroup>
          <TableHeader>
            <TableRow class="compare-row">
              <TableHead scope="col" class="compare-cell">Measure</TableHead>
              <TableHead v-for="(r, i) in [A, B]" :key="i" scope="col" class="compare-cell">
                <button v-if="nav" type="button" class="compare-run-open" :title="r.title" @click="nav.openRun(r.name, 'results')">{{ i === 0 ? 'A' : 'B' }} · {{ shortText(displayTitle(r.title), 44) }} <ArrowUpRight :size="12" aria-hidden="true" /></button>
                <RouterLink v-else :to="runLink(r.name)" :title="r.title">{{ i === 0 ? 'A' : 'B' }} · {{ shortText(displayTitle(r.title), 44) }} <ArrowUpRight :size="12" aria-hidden="true" /></RouterLink>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody v-for="section in sections" :key="section.title">
            <TableRow class="compare-row section"><TableHead scope="rowgroup" colspan="3" class="compare-cell">{{ section.title }}</TableHead></TableRow>
            <TableRow v-for="row in section.rows" :key="`${section.title}-${row.label}`" class="compare-row">
              <TableHead scope="row" class="compare-cell">{{ row.label }}</TableHead>
              <TableCell v-for="(v, i) in row.values" :key="i" class="compare-cell" :class="{ lead: row.lead === i }">
                <VerdictBadge v-if="v && v.pill" :decision="v.tone === 'stop' ? 'no_go' : v.tone" :label="v.pill" size="sm" />
                <ol v-else-if="v && v.list" class="compare-list"><li v-for="item in v.list" :key="item">{{ item }}</li></ol>
                <template v-else>{{ v ?? '—' }}</template>
                <small v-if="row.lead === i" class="compare-higher">higher</small>
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>
      <div class="compare-charts">
        <figure v-for="(r, i) in [A, B]" :key="i" class="compare-chart">
          <figcaption :title="r.title"><span>{{ i === 0 ? 'A' : 'B' }} · {{ shortText(displayTitle(r.title), 36) }}: purchase intent</span></figcaption>
          <EChart v-if="intentCharts[i]" :option="intentCharts[i]" :height="230" :label="`Purchase intent for ${r.title}, simulated`" :theme="theme" />
          <p v-else class="compare-empty">No buyer survey in this run.</p>
        </figure>
      </div>
    </template>
    <FxEmptyState v-else class="compare-fx-empty" :icon="GitCompare" :heading-level="embedded ? 3 : 2" :compact="embedded" title="Choose two experiments" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ArrowLeftRight, ArrowUpRight, CircleAlert, GitCompare, RefreshCw, Scale } from 'lucide-vue-next'
import { Button } from '../ui/button'
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from '../ui/table'
import EChart from './EChart.vue'
import LoadingSkeleton from './LoadingSkeleton.vue'
import InfoHint from './InfoHint.vue'
import { FxEmptyState, VerdictBadge } from '../fx'
import { api } from '../../workspace/api'
import { intentOption, sharedIntentMax } from '../../workspace/charts'
import { compareGapNote, compareSections, compareVerdict, displayTitle, sameRun, shortText } from '../../workspace/compareRuns'
import { runLink } from '../../router/links.js'
import { runListState } from '../../workspace/overviewInsights'
import { savedStatus, shouldCacheRun } from '../../workspace/runCard'
import { useChatNav } from '../../workspace/chatNav.js'
// [chat-inline] inside the chat, a run name opens that run here; outside it the links stay as they were
const nav = useChatNav()
const planPrompt = 'Help me plan a market test. Ask about my product, target audience, and decision.'

const props = defineProps({
  runs: { type: Array, default: () => [] },
  theme: { type: String, default: 'light' },
  // inside a chat message: no page header, and the picks live on the message instead of the address
  embedded: { type: Boolean, default: false },
  a: { type: String, default: '' },
  b: { type: String, default: '' },
  // the run list's own load, when the parent passes it: still loading, or the error it failed with
  listLoading: { type: Boolean, default: false },
  listError: { type: String, default: '' }
})
const emit = defineEmits(['pick', 'refresh'])

// "No saved experiments" only after a list request really came back empty. While the parent does not pass its
// load state, this page asks /api/runs once itself and uses that answer (and its runs) instead.
const fetchedRuns = ref([]), checking = ref(false), checkError = ref('')
const runList = computed(() => (props.runs.length ? props.runs : fetchedRuns.value))
async function checkList() {
  if (checking.value) return
  checking.value = true
  checkError.value = ''
  try {
    const list = await api('/api/runs')
    fetchedRuns.value = Array.isArray(list?.runs) ? list.runs : []
  } catch (e) {
    checkError.value = e?.message || 'The list of saved runs did not load.'
  } finally {
    checking.value = false
  }
}
function retryList() { checkError.value = ''; emit('refresh'); if (!props.listError) checkList() }
const listState = computed(() => runListState({ runs: runList.value, loading: props.listLoading, error: props.listError, checking: checking.value, checkError: checkError.value }))
watch(() => !props.runs.length && !props.listLoading && !props.listError, (missing) => { if (missing) checkList() }, { immediate: true })
const route = useRoute(), router = useRouter()
const picks = computed(() => (props.embedded
  ? { a: props.a || '', b: props.b || '' }
  : { a: String(route.query.a || ''), b: String(route.query.b || '') }))
const same = computed(() => sameRun(picks.value.a, picks.value.b))
const A = ref(null), B = ref(null), loading = ref(false), loadError = ref('')
const cache = new Map()

function setPicks(next) {
  if (props.embedded) emit('pick', { a: next.a || '', b: next.b || '' })
  else router.replace({ query: { ...route.query, a: next.a || undefined, b: next.b || undefined } })
}
const choose = (side, name) => setPicks({ ...picks.value, [side]: name })
const swap = () => setPicks({ a: picks.value.b, b: picks.value.a })

async function loadOne(name) {
  if (!name) return null
  if (cache.has(name)) return cache.get(name)
  const enc = encodeURIComponent(name)
  const d = await api(`/api/runs/${enc}`)
  const has = new Set(d.files || [])
  const file = (f) => (has.has(f) ? api(`/api/runs/${enc}/files/${f}`).catch(() => null) : null)
  const [feed, config, pitch, story] = await Promise.all([file('feed_test.json'), file('config.json'), file('pitch.json'), file('feed_story.json')])
  const people = (config?.persona_index || []).filter((r) => (r.kind || 'persona') === 'persona')
  // in run detail, `summary` is the saved summary.json; the decision's one-line summary sits inside it
  const decision = d.summary?.decision || {}
  const run = {
    name, title: d.title || name,
    decision: decision.decision || d.decision, decisionSummary: decision.summary || null,
    mk: d.summary?.marketing || null, feed, pitch, story,
    count: people.length || (Number(d.people) || null),
    poll: savedStatus(d).poll
  }
  // a run still running (or unfinished) is never cached, so the next load reads its current numbers
  if (shouldCacheRun(d)) cache.set(name, run)
  return run
}
let loadTicket = 0
async function load([a, b], { quiet = false } = {}) {
  const mine = ++loadTicket
  if (sameRun(a, b)) { A.value = B.value = null; loading.value = false; loadError.value = ''; return }
  if (!quiet) { loading.value = true; loadError.value = '' }
  try {
    const [ra, rb] = await Promise.all([loadOne(a), loadOne(b)])
    if (mine !== loadTicket) return
    A.value = ra
    B.value = rb
    loadError.value = ''
  } catch (e) {
    if (mine !== loadTicket) return
    A.value = B.value = null
    loadError.value = e?.message || 'The server did not answer.'
  } finally {
    if (mine === loadTicket && !quiet) loading.value = false
  }
}
watch(() => [picks.value.a, picks.value.b], () => load([picks.value.a, picks.value.b]), { immediate: true })
function reload() { cache.clear(); load([picks.value.a, picks.value.b]) }

// while either side is still running, re-read both every few seconds, quietly (no skeleton flicker)
const anyLive = computed(() => [A.value, B.value].some((r) => r && r.poll))
let liveTimer = null
watch(anyLive, (on) => {
  clearInterval(liveTimer)
  liveTimer = on ? setInterval(() => load([picks.value.a, picks.value.b], { quiet: true }), 5000) : null
})
onBeforeUnmount(() => clearInterval(liveTimer))

const sections = computed(() => compareSections(A.value, B.value))
const verdict = computed(() => compareVerdict(A.value, B.value))
const gapNote = computed(() => compareGapNote(A.value, B.value))
// both intent charts share one y-axis top, so equal bars mean equal shares (#664)
const intentCharts = computed(() => {
  void props.theme   // re-read the palette when light or dark changes
  const max = sharedIntentMax([A.value?.mk, B.value?.mk])
  return [A.value, B.value].map((r) => intentOption(r?.mk, { max }))
})
</script>

<style scoped>
.compare-run-open { padding: 0; border: 0; background: none; color: inherit; font: inherit; font-weight: inherit; text-align: left; cursor: pointer; }
.compare-run-open:hover { color: var(--accent); }
.compare-run-open:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
/* one page container: centred, the same side padding as the overview (CO5) */
.compare { box-sizing: border-box; width: 100%; max-width: 1120px; margin: 0 auto; padding: 36px 40px 40px; }
.compare.embedded { max-width: none; margin: 14px 0 0; padding: 0; }
.compare-head h1 { display: flex; align-items: center; gap: 10px; font-size: 22px; font-weight: 650; letter-spacing: -0.3px; }
.compare-head h1 svg { color: var(--accent); flex-shrink: 0; }
.compare-head { margin-bottom: 20px; }
.compare-pick { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; margin: 0 0 20px; }
.compare.embedded .compare-pick { margin: 0 0 14px; }
.compare-pick label { display: flex; flex-direction: column; gap: 5px; flex: 1; min-width: 200px; font-size: 12px; font-weight: 600; color: var(--muted); }
.compare-pick select { width: 100%; height: 36px; padding: 0 10px; border: 1px solid var(--line); border-radius: 8px; background: var(--panel); color: var(--text); font: inherit; font-size: 13px; text-overflow: ellipsis; }
.compare-swap { flex-shrink: 0; }
.compare-verdict { display: flex; align-items: flex-start; gap: 8px; margin: 0 0 12px; font-size: 14px; line-height: 1.55; color: var(--text); }
.compare-verdict > svg { flex: none; margin-top: 3px; color: var(--accent); }
.compare-verdict > span { flex: 1; min-width: 0; }
.compare-verdict small, .compare-table thead small { font-size: var(--text-caption); font-weight: 500; color: var(--muted); border: 1px solid var(--line); border-radius: 999px; padding: 0 7px; white-space: nowrap; }
.compare-table-wrap { border: 1px solid var(--line); border-radius: 12px; overflow: hidden; background: var(--panel); }
.compare-table-wrap :deep(.compare-table) { width: 100%; border-collapse: collapse; table-layout: fixed; line-height: 1.5; }
.compare-row:hover { background: none; }
.compare-cell { white-space: normal; height: auto; }
.compare-col-measure { width: 26%; }
.compare-table th, .compare-table td { padding: 10px 14px; text-align: left; vertical-align: top; border-top: 1px solid var(--line); overflow-wrap: anywhere; min-width: 0; }
.compare-table th + th, .compare-table th + td, .compare-table td + td { border-left: 1px solid var(--line); }
.compare-table thead th { border-top: 0; background: var(--panel-2); font-weight: 600; }
.compare-table thead a { color: inherit; text-decoration: none; }
.compare-table thead a:hover { color: var(--accent); }
.compare-table tr.section th { padding: 7px 14px; background: var(--panel-2); font-size: 12px; font-weight: 650; color: var(--text); }
.compare-table tbody th[scope='row'] { font-weight: 400; color: var(--muted); }
.compare-table td.lead { font-weight: 650; }
.compare-higher { display: inline-block; margin-left: 6px; font-size: var(--text-caption); font-weight: 500; color: var(--accent); border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--line)); border-radius: 999px; padding: 0 7px; }
.compare-list { margin: 0; padding-left: 18px; display: grid; gap: 3px; }
.compare-charts { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 16px; }
.compare-chart { margin: 0; border: 1px solid var(--line); border-radius: 12px; padding: 14px; background: var(--panel); min-width: 0; }
.compare-chart figcaption { font-size: 13px; font-weight: 600; margin-bottom: 6px; display: flex; justify-content: space-between; gap: 8px; }
.compare-chart figcaption span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.compare-chart small { color: var(--muted); font-weight: 400; flex: none; }
.compare-empty { color: var(--muted); font-size: 13px; padding: 16px 4px; }
.compare-fx-empty :deep(.fx-empty__actions) a { text-decoration: none; }
.compare-alert { display: flex; align-items: flex-start; gap: 12px; padding: 14px 16px; border: 1px solid color-mix(in srgb, var(--no) 40%, var(--line)); border-radius: 12px; background: color-mix(in srgb, var(--no) 6%, var(--panel)); color: var(--text); }
.compare-alert > svg { flex-shrink: 0; margin-top: 2px; color: var(--no); }
.compare-alert > div { flex: 1; min-width: 0; }
.compare-alert strong { display: block; font-size: 13px; font-weight: 600; }
.compare-alert p { margin-top: 3px; font-size: 12px; line-height: 1.6; color: var(--muted); overflow-wrap: anywhere; }
.compare-alert > button { flex-shrink: 0; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
@media (max-width: 1100px) { .compare { padding: 26px 24px 32px; } }
@media (max-width: 760px) {
  .compare { padding: 24px 16px 32px; }
  .compare.embedded { padding: 0; }
  .compare-table-wrap :deep(.compare-table) { font-size: var(--text-caption); }
  .compare-col-measure { width: 30%; }
  .compare-table th, .compare-table td { padding: 8px 9px; }
  .compare-charts { grid-template-columns: 1fr; }
  .compare-alert { flex-wrap: wrap; }
  .compare-alert > button { margin-left: 30px; }
}
.compare-title-row { display: flex; align-items: center; gap: 8px; }
</style>
