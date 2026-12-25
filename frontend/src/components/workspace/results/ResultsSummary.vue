<template>
  <!-- [run-index] results that always exist: read from the run's local index (GET /api/workspace/runs/<run>/results) -->
  <section class="rs" :aria-label="`Results of ${data?.title || name}`" :aria-busy="loading">
    <LoadingSkeleton v-if="loading && !data" variant="cards" :lines="4" label="Reading the run" />
    <p v-else-if="error && !data" class="rs-error" role="alert">{{ error }} <button type="button" class="rs-link" @click="load">Try again</button></p>
    <template v-else-if="data">
      <header class="rs-head">
        <div class="rs-verdict">
          <span v-if="decision" class="dw-decision rs-pill" :class="decisionTone(decision.decision)">{{ decision.derived ? 'Derived verdict' : 'Verdict' }}: <b>{{ verdictLabel(decision.decision) }}</b></span>
          <span v-else class="dw-decision rs-pill">No verdict yet</span>
          <InfoHint :label="decision?.derived ? 'How this verdict was derived' : 'About these numbers'" :theme="theme">{{ decision?.derived ? `${decision.basis} ` : '' }}{{ data.note }}</InfoHint>
        </div>
        <p v-if="decision?.summary" class="rs-summary">{{ decision.summary }}</p>
      </header>

      <ul v-if="data.missing?.length" class="rs-missing" aria-label="What this run is missing">
        <li v-for="m in data.missing" :key="m">{{ m }}</li>
      </ul>
      <p v-if="data.related_runs?.length" class="rs-related">
        Results for the same brief are saved in
        <template v-for="(r, i) in data.related_runs" :key="r.name"><RouterLink :to="`/workspace/runs/${encodeURIComponent(r.name)}`">{{ r.name }}</RouterLink>{{ i < data.related_runs.length - 1 ? ', ' : '' }}</template>.
      </p>

      <dl v-if="tiles.length" class="rs-tiles">
        <div v-for="t in tiles" :key="t.key"><dt>{{ t.label }}</dt><dd>{{ t.value }}</dd></div>
      </dl>

      <div v-if="overall" class="rs-shares" aria-label="Would they do it">
        <p><b>Yes</b> {{ shareText(overall.yes) }}</p>
        <p><b>Maybe</b> {{ shareText(overall.maybe) }}</p>
        <p><b>No</b> {{ shareText(overall.no) }}</p>
        <p class="rs-muted">of {{ overall.n.toLocaleString('en-US') }} answers<template v-if="data.offer?.goal"> to “{{ data.offer.goal }}”</template></p>
      </div>

      <p v-if="closeCalls.length" class="rs-close">
        <span>Close call between {{ closeCalls.map((c) => `${c.leader} and ${c.runner_up}`).join('; ') }}</span>
        <InfoHint label="Why this is a close call" :theme="theme">{{ closeCalls.map((c) => c.note).join(' ') }}</InfoHint>
      </p>
      <div v-if="charts.length" class="rs-charts">
        <RunIndexChart v-for="c in charts" :key="c.id || c.title" :chart="c" :theme="theme" />
      </div>

      <section v-if="data.objections?.length" class="rs-block">
        <h4>What held people back</h4>
        <ol class="rs-list">
          <li v-for="o in data.objections" :key="o.type">
            <p><b>{{ o.label }}</b> <span class="rs-muted">{{ objectionCounts(o) }}</span></p>
            <blockquote v-for="(q, i) in o.quotes.slice(0, compact ? 1 : 2)" :key="i">“{{ q.text }}”<cite v-if="q.segment"> {{ q.segment }}<template v-if="q.country">, {{ q.country }}</template></cite></blockquote>
          </li>
        </ol>
      </section>

      <div v-if="!compact && (data.positives?.length || data.negatives?.length)" class="rs-two">
        <section v-if="data.positives?.length" class="rs-block">
          <h4>Words that came up more in yes and maybe answers</h4>
          <ul class="rs-list">
            <li v-for="r in data.positives.slice(0, 4)" :key="r.word"><p><b>{{ r.word }}</b> <span class="rs-muted">{{ r.people.toLocaleString('en-US') }} people</span></p><blockquote v-if="r.quotes[0]">“{{ r.quotes[0] }}”</blockquote></li>
          </ul>
        </section>
        <section v-if="data.negatives?.length" class="rs-block">
          <h4>Words that came up more in no answers</h4>
          <ul class="rs-list">
            <li v-for="r in data.negatives.slice(0, 4)" :key="r.word"><p><b>{{ r.word }}</b> <span class="rs-muted">{{ r.people.toLocaleString('en-US') }} people</span></p><blockquote v-if="r.quotes[0]">“{{ r.quotes[0] }}”</blockquote></li>
          </ul>
        </section>
      </div>

      <section v-if="!compact && minds" class="rs-block">
        <h4>What changed minds</h4>
        <p v-if="minds.pitch">After the sales rebuttal, {{ minds.pitch.warmer.toLocaleString('en-US') }} of {{ minds.pitch.n.toLocaleString('en-US') }} people moved warmer and {{ minds.pitch.cooler.toLocaleString('en-US') }} moved cooler.</p>
        <blockquote v-for="(q, i) in (minds.pitch?.quotes || []).slice(0, 2)" :key="`p${i}`">“{{ q.text }}”<cite> {{ q.segment }}, {{ q.from }} to {{ q.to }}</cite></blockquote>
        <template v-if="minds.would_change?.themes?.length">
          <p>Asked what would change their mind, {{ minds.would_change.answered.toLocaleString('en-US') }} maybe and no voters most often mentioned:</p>
          <ul class="rs-chips"><li v-for="t in minds.would_change.themes" :key="t.word">{{ t.word }} <span class="rs-muted">{{ t.share }}%</span></li></ul>
        </template>
      </section>

      <section v-if="!compact && data.feed" class="rs-block">
        <h4>Ads in the feed</h4>
        <p>Best ad: <b>{{ bestAd }}</b>. <span v-if="data.feed.landing_drops?.length">People who left the landing page mostly cited {{ data.feed.landing_drops.slice(0, 2).map((d) => d.label.toLowerCase()).join(' and ') }}.</span></p>
      </section>

      <section v-if="data.research" class="rs-block">
        <h4>What real people say (research)</h4>
        <p>{{ data.research.quotes }} real quotes<template v-if="data.research.query"> about “{{ data.research.query }}”</template><template v-if="data.research.sentiment">: {{ data.research.sentiment.pos || 0 }} positive, {{ data.research.sentiment.neg || 0 }} negative, {{ data.research.sentiment.neu || 0 }} neutral</template>.</p>
      </section>

      <details v-if="data.reports?.length" class="rs-reports" :open="!overall && !compact">
        <summary>What each saved report says ({{ data.reports.length }})</summary>
        <ul>
          <li v-for="r in data.reports" :key="r.file"><b>{{ r.title }}</b> <code>{{ r.file }}</code><span>{{ r.line }}</span></li>
        </ul>
      </details>
    </template>
  </section>
</template>
<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import LoadingSkeleton from '../LoadingSkeleton.vue'
import InfoHint from '../InfoHint.vue'
import RunIndexChart from './RunIndexChart.vue'
import { api } from '../../../workspace/api.js'
import { decisionTone } from '../../../workspace/charts.js'
import { headlineTiles, objectionText, shareText, summaryDecision, verdictLabel } from '../../../workspace/runIndex.js'

const props = defineProps({
  name: { type: String, required: true },
  theme: { type: String, default: 'light' },
  // a shorter card for the chat: the verdict, numbers, charts and objections
  compact: { type: Boolean, default: false }
})
const emit = defineEmits(['loaded'])
const data = ref(null), loading = ref(false), error = ref('')
let ticket = 0

async function load() {
  const mine = ++ticket
  loading.value = true; error.value = ''
  try {
    const d = await api(`/api/workspace/runs/${encodeURIComponent(props.name)}/results`)
    if (mine !== ticket) return
    data.value = d
    emit('loaded', d)
  } catch (e) {
    if (mine === ticket) error.value = e.message || 'Could not read this run.'
  } finally {
    if (mine === ticket) loading.value = false
  }
}
onMounted(load)
watch(() => props.name, load)

const decision = computed(() => summaryDecision(data.value))
const tiles = computed(() => headlineTiles(data.value))
const overall = computed(() => data.value?.verdicts?.overall?.n ? data.value.verdicts.overall : null)
const charts = computed(() => {
  const all = Array.isArray(data.value?.charts) ? data.value.charts : []
  return props.compact ? all.filter((c) => ['verdict_segment', 'verdict_country', 'objections', 'social'].includes(c.id)).slice(0, 3) : all
})
const minds = computed(() => {
  const m = data.value?.minds_changed
  return m && (m.pitch || m.would_change?.themes?.length) ? m : null
})
// the dashboard's segment shrink: a lead under 3 points once simulated gaps are shrunk, or a thin top group
const closeCalls = computed(() => Object.values(data.value?.shrink || {}).filter((s) => s && s.close_call && s.leader && s.runner_up))
const objectionCounts = (o) => objectionText(o)
const bestAd = computed(() => {
  const f = data.value?.feed
  const row = (f?.creatives || []).find((c) => c.id === f?.best)
  return row ? `${row.name || row.id}${row.expected_ctr != null ? ` (${row.expected_ctr}% expected click rate)` : ''}` : f?.best || ''
})
defineExpose({ load })
</script>
<style scoped>
.rs { display: grid; gap: 14px; min-width: 0; }
.rs-head { display: grid; gap: 6px; }
.rs-verdict { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.rs-pill { font-size: 12px; padding: 2px 10px; }
.rs-summary { margin: 0; font-size: 13.5px; line-height: 1.55; color: var(--text); }
.rs-missing { margin: 0; padding: 10px 14px 10px 30px; border: 1px dashed var(--line); border-radius: 12px; color: var(--text); font-size: 13px; line-height: 1.6; }
.rs-related { margin: 0; font-size: 13px; }
.rs-related a { color: var(--accent); font-weight: 550; }
.rs-tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; margin: 0; }
.rs-tiles div { padding: 10px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel); }
.rs-tiles dt { font-size: 11.5px; color: var(--muted); }
.rs-tiles dd { margin: 2px 0 0; font-size: 18px; font-weight: 600; font-variant-numeric: tabular-nums; }
.rs-shares { display: flex; flex-wrap: wrap; gap: 6px 18px; align-items: baseline; font-size: 13.5px; }
.rs-shares p { margin: 0; font-variant-numeric: tabular-nums; }
.rs-close { display: flex; align-items: center; gap: 6px; margin: 0; font-size: 13px; }
.rs-charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); gap: 12px; }
.rs-block h4 { margin: 0 0 8px; font-size: 13px; font-weight: 600; }
.rs-block p { margin: 0 0 6px; font-size: 13px; line-height: 1.6; }
.rs-list { margin: 0; padding-left: 18px; display: grid; gap: 10px; font-size: 13px; }
.rs-list p { margin: 0; }
blockquote { margin: 4px 0 0; padding: 0 0 0 10px; border-left: 2px solid var(--line); color: var(--text); font-size: 12.5px; line-height: 1.55; overflow-wrap: anywhere; }
cite { color: var(--muted); font-style: normal; font-size: 11.5px; }
.rs-muted { color: var(--muted); }
.rs-two { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr)); gap: 14px; }
.rs-chips { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; }
.rs-chips li { padding: 2px 9px; border: 1px solid var(--line); border-radius: 999px; }
.rs-reports summary { cursor: pointer; font-size: 13px; font-weight: 550; padding: 6px 0; min-height: 24px; }
.rs-reports summary:focus-visible, .rs-link:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
.rs-reports ul { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 8px; font-size: 12.5px; }
.rs-reports li { display: grid; gap: 2px; padding-bottom: 8px; border-bottom: 1px solid var(--line); }
.rs-reports li code { font-size: 11px; color: var(--muted); overflow-wrap: anywhere; }
.rs-reports li span { line-height: 1.5; overflow-wrap: anywhere; }
.rs-error { margin: 0; color: #b42318; font-size: 13px; }
.rs-link { border: 0; background: none; color: var(--accent); cursor: pointer; padding: 0; font: inherit; text-decoration: underline; }
</style>
