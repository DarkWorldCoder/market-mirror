<template>
  <!-- Every experiment at once, inside the chat: key numbers, the sortable list of runs (each opens in the chat, two
       can be compared in the chat), then intent, objections, spend and real-people checks across runs. Free. -->
  <div class="xo">
    <div class="xo-stats" role="group" aria-label="All experiments in numbers">
      <StatTile compact label="Experiments" :value="stats.runs" :icon="FlaskConical" :caption="stats.checked ? `${stats.checked} checked with real people` : 'none checked with real people yet'" />
      <StatTile compact label="People" :value="stats.people" :icon="UsersRound" caption="across every run" />
      <StatTile compact label="Go verdicts" :value="stats.go" :icon="CircleCheck" :caption="otherVerdicts" />
      <StatTile compact label="Model spend" :value="stats.spend_usd" format="currency" :decimals="stats.spend_usd < 10 ? 2 : 0" :icon="Wallet" caption="estimate at list prices" />
    </div>

    <section class="xo-runs" :aria-labelledby="`${uid}-runs`">
      <div class="xo-runs-head">
        <h4 :id="`${uid}-runs`">Every run <small>{{ rows.length }}</small></h4>
        <div class="xo-compare" role="group" aria-label="Compare two runs">
          <span aria-live="polite">{{ picked.length === 2 ? 'Two runs picked' : picked.length === 1 ? 'Pick one more to compare' : 'Pick two runs to compare' }}</span>
          <button type="button" class="xo-btn" :disabled="picked.length !== 2 || !nav" @click="compare"><GitCompare :size="14" aria-hidden="true" />Compare</button>
        </div>
      </div>

      <div class="xo-table-wrap">
        <table class="xo-table">
          <caption class="sr-only">Every saved run. Sort by a column; open a run here in the chat.</caption>
          <thead>
            <tr>
              <th scope="col" class="xo-pick"><span class="sr-only">Pick to compare</span></th>
              <th v-for="c in columns" :key="c.key" scope="col" :aria-sort="sortKey === c.key ? (sortDir === 'asc' ? 'ascending' : 'descending') : undefined" :class="c.cls">
                <button type="button" class="xo-sort" @click="sortBy(c.key)">{{ c.label }}<ArrowUpDown v-if="sortKey !== c.key" :size="12" aria-hidden="true" /><ArrowUp v-else-if="sortDir === 'asc'" :size="12" aria-hidden="true" /><ArrowDown v-else :size="12" aria-hidden="true" /></button>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in shownRows" :key="r.name" :class="{ picked: picked.includes(r.name) }">
              <td class="xo-pick"><input type="checkbox" :id="`${uid}-pick-${r.name}`" :checked="picked.includes(r.name)" :disabled="!picked.includes(r.name) && picked.length >= 2" :aria-label="`Pick ${r.title} to compare`" @change="toggle(r.name)" /></td>
              <th scope="row" class="xo-title" data-label="Run">
                <button v-if="nav" type="button" class="xo-open" :title="r.title" @click="nav.openRun(r.name, 'results')">{{ r.title }}<ChevronRight :size="14" aria-hidden="true" /></button>
                <RouterLink v-else :to="`/workspace/runs/${encodeURIComponent(r.name)}`" class="xo-open" :title="r.title">{{ r.title }}</RouterLink>
              </th>
              <td data-label="Date">{{ r.date || '–' }}</td>
              <td data-label="People" class="num">{{ r.people == null ? '–' : r.people.toLocaleString('en-US') }}</td>
              <td data-label="Verdict"><VerdictBadge v-if="r.decision !== 'unrecorded'" :decision="r.decision === 'no_go' ? 'no-go' : r.decision" size="sm" /><span v-else class="xo-muted">No verdict</span></td>
              <td data-label="Would buy" class="num">{{ r.rate == null ? '–' : `${Math.round(r.rate * 10) / 10}%` }}</td>
              <td data-label="Spend" class="num">{{ r.spend == null ? '–' : usd(r.spend) }}</td>
              <td data-label="Real check">{{ r.checked ? (r.n_real ? `${r.n_real.toLocaleString('en-US')} real answers` : 'Checked') : '–' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <button v-if="sorted.length > limit" type="button" class="xo-btn xo-more" :aria-expanded="all" @click="all = !all">{{ all ? 'Show fewer' : `Show all ${sorted.length} runs` }}</button>
    </section>

    <div class="xo-panels">
      <IntentPanel :heading-level="4" :intent="insights.intent" />
      <ObjectionsPanel :heading-level="4" :objections="insights.objections" />
      <TrustPanel :heading-level="4" :trust="insights.trust" :forecasts="insights.forecasts" :total-runs="insights.total_runs" :runs="runs" />
      <SpendPanel :heading-level="4" :spend="insights.spend" />
    </div>
  </div>
</template>

<script setup>
import { computed, ref, useId } from 'vue'
import { RouterLink } from 'vue-router'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronRight, CircleCheck, FlaskConical, GitCompare, UsersRound, Wallet } from 'lucide-vue-next'
import StatTile from '../../fx/StatTile.vue'
import VerdictBadge from '../../fx/VerdictBadge.vue'
import IntentPanel from '../overview/IntentPanel.vue'
import ObjectionsPanel from '../overview/ObjectionsPanel.vue'
import TrustPanel from '../overview/TrustPanel.vue'
import SpendPanel from '../overview/SpendPanel.vue'
import { useChatNav } from '../../../workspace/chatNav.js'
import { experimentsOverview, sortRows } from '../../../workspace/experimentsOverview.js'
import { usd } from '../../../workspace/overviewInsights.js'

const props = defineProps({
  insights: { type: Object, required: true },
  runs: { type: Array, default: () => [] }
})
const nav = useChatNav()
const uid = useId()
const data = computed(() => experimentsOverview(props.insights, props.runs))
const stats = computed(() => data.value.stats)
const rows = computed(() => data.value.rows)
const otherVerdicts = computed(() => {
  const s = stats.value
  const parts = [s.iterate && `${s.iterate} iterate`, s.no_go && `${s.no_go} no-go`].filter(Boolean)
  return parts.length ? parts.join(' · ') : s.go ? 'no iterate or no-go' : 'no verdicts yet'
})

const columns = [
  { key: 'title', label: 'Run' }, { key: 'date', label: 'Date' }, { key: 'people', label: 'People', cls: 'num' },
  { key: 'decision', label: 'Verdict' }, { key: 'rate', label: 'Would buy', cls: 'num' }, { key: 'spend', label: 'Spend', cls: 'num' },
  { key: 'checked', label: 'Real check' }
]
const sortKey = ref('date'), sortDir = ref('desc')
function sortBy(key) {
  if (sortKey.value === key) sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
  else { sortKey.value = key; sortDir.value = key === 'title' || key === 'decision' ? 'asc' : 'desc' }
}
const sorted = computed(() => sortRows(rows.value, sortKey.value, sortDir.value))
const limit = 12, all = ref(false)
const shownRows = computed(() => (all.value ? sorted.value : sorted.value.slice(0, limit)))

const picked = ref([])
function toggle(name) {
  picked.value = picked.value.includes(name) ? picked.value.filter((n) => n !== name) : [...picked.value, name].slice(-2)
}
function compare() {
  if (picked.value.length === 2 && nav?.compare(picked.value[0], picked.value[1])) picked.value = []
}
</script>

<style scoped>
.xo { display: grid; gap: 14px; min-width: 0; }
.xo-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.xo-runs { min-width: 0; border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }
.xo-runs-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 12px; border-bottom: 1px solid var(--line); }
.xo-runs-head h4 { margin: 0; font-size: 13px; font-weight: 600; }
.xo-runs-head h4 small { margin-left: 4px; color: var(--muted); font-weight: 500; }
.xo-compare { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); }
.xo-btn { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; padding: 4px 12px; border: 1px solid var(--line); border-radius: 9px; background: var(--panel); color: var(--text); font: inherit; font-size: 12.5px; font-weight: 500; cursor: pointer; }
.xo-btn:hover:not(:disabled) { background: var(--panel-2); }
.xo-btn:disabled { opacity: .5; cursor: not-allowed; }
.xo-btn:focus-visible, .xo-sort:focus-visible, .xo-open:focus-visible, .xo-pick input:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.xo-more { margin: 8px 12px 10px; }
.xo-table-wrap { overflow-x: auto; max-height: 460px; overflow-y: auto; overscroll-behavior: contain; }
.xo-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.xo-table th, .xo-table td { padding: 8px 10px; text-align: left; border-bottom: 1px solid var(--line); vertical-align: middle; }
.xo-table thead th { position: sticky; top: 0; z-index: 1; background: var(--panel); font-weight: 600; color: var(--muted); white-space: nowrap; }
.xo-table tbody tr:last-child > * { border-bottom: 0; }
.xo-table tbody tr.picked { background: color-mix(in srgb, var(--accent) 7%, var(--panel)); }
.xo-table .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.xo-table thead th.num .xo-sort { margin-left: auto; }
.xo-sort { display: inline-flex; align-items: center; gap: 4px; min-height: 28px; padding: 0; border: 0; background: none; color: inherit; font: inherit; cursor: pointer; }
.xo-pick { width: 34px; }
.xo-pick input { width: 18px; height: 18px; accent-color: var(--accent); cursor: pointer; }
.xo-title { font-weight: 500; max-width: 280px; }
.xo-open { display: inline-flex; align-items: center; gap: 4px; max-width: 100%; min-height: 32px; padding: 0; border: 0; background: none; color: var(--text); font: inherit; font-weight: 550; text-align: left; text-decoration: none; cursor: pointer; overflow-wrap: anywhere; }
.xo-open:hover { color: var(--accent); }
.xo-open svg { flex-shrink: 0; color: var(--muted); }
.xo-muted { color: var(--muted); }
.xo-panels { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
.xo-panels :deep(.ovi-panel) { margin: 0; }
@media (max-width: 760px) {
  .xo-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .xo-panels { grid-template-columns: minmax(0, 1fr); }
}
/* phone: each run becomes a small card with labelled values */
@media (max-width: 600px) {
  .xo-table-wrap { max-height: none; }
  .xo-table thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
  .xo-table, .xo-table tbody { display: block; }
  .xo-table tbody tr { display: grid; grid-template-columns: 34px minmax(0, 1fr) minmax(0, 1fr); gap: 2px 10px; padding: 10px 12px; border-bottom: 1px solid var(--line); }
  .xo-table tbody tr > * { padding: 0; border: 0; text-align: left; }
  .xo-table td.xo-pick { grid-row: span 4; padding-top: 6px; }
  .xo-table .xo-title { grid-column: 2 / -1; max-width: none; }
  .xo-table td[data-label]::before { content: attr(data-label) ' '; display: block; font-size: 10.5px; color: var(--muted); }
  .xo-table .num { text-align: left; }
  .xo-open { min-height: 40px; }
}
</style>
