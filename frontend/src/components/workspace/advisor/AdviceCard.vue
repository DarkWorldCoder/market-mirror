<!--
  [advisor] The advice card: what worked, what did not, the best next step, other ideas, what to check with real
  people and how far to trust it. Built by app/services/advisor.py from saved files (no model call). Pass `advice`
  (from the chat agent's advise tool) or `run` / `scope` and the card fetches /api/advisor itself.
  Every button emits `act` with the idea; the parent decides whether it fills the message box or goes to the chat
  agent (which shows the approval card before anything spends).
-->
<template>
  <section class="advice" :aria-labelledby="headingId" :aria-busy="loading ? 'true' : undefined">
    <header class="advice-head">
      <Lightbulb :size="16" aria-hidden="true" />
      <h3 :id="headingId">{{ heading }}</h3>
      <VerdictBadge v-if="decision" :decision="decision" :label="derived ? `${decisionText(decision)} (derived)` : ''" size="sm" />
    </header>

    <div v-if="loading" class="advice-loading"><ShimmerSkeleton :lines="5" height="12px" /><span class="advice-sr">Reading the saved run</span></div>

    <div v-else-if="error" class="advice-error" role="alert">
      <p><CircleAlert :size="15" aria-hidden="true" />{{ error }}</p>
      <button type="button" @click="load">Try again</button>
    </div>

    <FxEmptyState v-else-if="data && data.kind === 'empty'" compact :heading-level="4" :icon="FlaskConical" title="No runs yet" :description="data.note">
      <button v-if="best" type="button" class="advice-primary" :disabled="busy" @click="emit('act', best)">{{ best.title }} <small>{{ costText(best) }}</small></button>
    </FxEmptyState>

    <template v-else-if="data">
      <p v-if="data.note" class="advice-note">{{ data.note }}</p>

      <div v-if="best" class="advice-best">
        <span class="advice-kicker">Best next step</span>
        <p class="advice-best-title">{{ best.title }}</p>
        <p class="advice-why">{{ best.why }}</p>
        <div class="advice-actions">
          <button type="button" class="advice-primary" :disabled="busy" :title="chipTitle(best)" @click="emit('act', best)">
            {{ actLabel(best) }} <small>{{ costText(best) }}</small>
          </button>
          <!-- [advisor] AUTOPILOT HOOK: shown only when the Autopilot runner (#960) is on this branch and the parent
               passes `autopilot`; until then the best step goes through the chat and its approval card. -->
          <button v-if="autopilot && best.autopilot?.available" type="button" :disabled="busy" @click="emit('autopilot', best)">Run this with Autopilot</button>
        </div>
      </div>

      <div v-if="worked.length || didnt.length" class="advice-cols">
        <div v-if="worked.length" role="group" class="advice-sec" :aria-labelledby="`${headingId}-w`">
          <h4 :id="`${headingId}-w`"><ThumbsUp :size="14" aria-hidden="true" />What worked</h4>
          <ol class="advice-list">
            <li v-for="w in worked" :key="w.area + w.title">
              <span class="advice-area">{{ areaLabel(w.area) }}</span>
              <span class="advice-item"><b>{{ w.title }}</b><span v-if="valueText(w)" class="advice-val">{{ valueText(w) }}</span></span>
              <span class="advice-detail">{{ w.detail }}</span>
            </li>
          </ol>
        </div>
        <div v-if="didnt.length" role="group" class="advice-sec" :aria-labelledby="`${headingId}-d`">
          <h4 :id="`${headingId}-d`"><ThumbsDown :size="14" aria-hidden="true" />What didn't</h4>
          <ol class="advice-list">
            <li v-for="d in didnt" :key="d.area + d.title">
              <span class="advice-area">{{ areaLabel(d.area) }}</span>
              <span class="advice-item"><b>{{ d.title }}</b><span v-if="valueText(d)" class="advice-val">{{ valueText(d) }}</span></span>
              <span class="advice-detail">{{ d.detail }}<template v-if="d.reasons?.length"> {{ d.reasons.join(' · ') }}</template></span>
            </li>
          </ol>
        </div>
      </div>

      <div v-if="workspace" role="group" class="advice-sec" :aria-labelledby="`${headingId}-x`">
        <h4 :id="`${headingId}-x`"><Layers :size="14" aria-hidden="true" />Across {{ data.runs }} runs</h4>
        <ul class="advice-plain">
          <li v-for="r in acrossLines" :key="r">{{ r }}</li>
        </ul>
      </div>

      <div v-if="ideas.length" role="group" class="advice-sec" :aria-labelledby="`${headingId}-i`">
        <h4 :id="`${headingId}-i`"><Sparkles :size="14" aria-hidden="true" />Other ideas</h4>
        <ol class="advice-ideas">
          <li v-for="i in ideas" :key="i.id">
            <div class="advice-idea-text"><b>{{ i.title }}</b><span class="advice-detail">{{ i.why }}</span></div>
            <button type="button" :class="['advice-cost', i.cost]" :data-action="chipAction(i)" :disabled="busy" :title="chipTitle(i)" :aria-label="`${i.title}: ${costText(i)}`" @click="emit('act', i)">{{ costText(i) }}</button>
          </li>
        </ol>
      </div>

      <div v-if="check" role="group" class="advice-sec" :aria-labelledby="`${headingId}-r`">
        <h4 :id="`${headingId}-r`"><UsersRound :size="14" aria-hidden="true" />Check with real people</h4>
        <p v-if="check.people_needed" class="advice-detail">Ask about <b>{{ check.people_needed.toLocaleString('en-US') }} people</b><template v-if="check.who">: {{ check.who }}</template>.</p>
        <ol v-if="check.questions?.length" class="advice-plain">
          <li v-for="q in check.questions.slice(0, 4)" :key="q.question">{{ q.question }}</li>
        </ol>
        <p v-if="check.triage" class="advice-detail">Real A/B test: {{ check.triage.test_for_real.join(' vs ') }}<template v-if="check.triage.n_per_arm">, about {{ check.triage.n_per_arm.toLocaleString('en-US') }} per arm</template><template v-if="check.triage.days">, {{ check.triage.days }} days</template>.</p>
      </div>

      <div v-if="trust.length || grade" role="group" class="advice-sec advice-trust" :aria-labelledby="`${headingId}-c`">
        <h4 :id="`${headingId}-c`"><ShieldQuestion :size="14" aria-hidden="true" />Confidence<span v-if="grade" class="advice-grade">Evidence {{ grade }}<template v-if="GRADE_TEXT[grade]">: {{ GRADE_TEXT[grade].toLowerCase() }}</template></span></h4>
        <ul v-if="trust.length" class="advice-plain"><li v-for="t in trust" :key="t">{{ t }}</li></ul>
      </div>

      <div v-if="canExplain" class="advice-actions advice-foot">
        <button type="button" :disabled="busy" title="Uses one model call. You see the cost and approve it first." @click="emit('act', explainIdea)">Explain in plain words <small>Asks first</small></button>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { CircleAlert, FlaskConical, Layers, Lightbulb, ShieldQuestion, Sparkles, ThumbsDown, ThumbsUp, UsersRound } from 'lucide-vue-next'
import FxEmptyState from '../../fx/FxEmptyState.vue'
import ShimmerSkeleton from '../../fx/ShimmerSkeleton.vue'
import VerdictBadge from '../../fx/VerdictBadge.vue'
import { decisionText } from '../../../workspace/compareRuns.js'
import { GRADE_TEXT, areaLabel, chipAction, chipTitle, costText, fetchAdvice, trustLines, valueText } from '../../../workspace/advisor.js'

const props = defineProps({
  advice: { type: Object, default: null },
  run: { type: String, default: '' },
  scope: { type: String, default: 'auto' },
  busy: Boolean,
  /** [advisor] Autopilot hook: true once the Autopilot runner is available. */
  autopilot: Boolean
})
const emit = defineEmits(['act', 'autopilot', 'loaded'])
const headingId = `advice-${++adviceSeq}` // unique per card: two cards in one chat never share heading ids
const fetched = ref(null), loading = ref(false), error = ref('')
let controller = null

const data = computed(() => props.advice || fetched.value)
const workspace = computed(() => data.value?.kind === 'workspace_advice')
const heading = computed(() => {
  const d = data.value
  if (!d) return 'Advice'
  if (d.kind === 'workspace_advice') return 'What works for you'
  if (d.kind === 'empty') return 'Where to start'
  return `What to do next: ${d.title || d.run}`
})
const decision = computed(() => data.value?.decision?.decision || '')
const derived = computed(() => !!data.value?.decision?.derived)   // no saved decision: derived from the answers
const best = computed(() => data.value?.best_next || null)
const worked = computed(() => (data.value?.worked || []).slice(0, 4))
const didnt = computed(() => (data.value?.didnt || []).slice(0, 5))
const ideas = computed(() => (data.value?.ideas || []).slice(0, 5))
const check = computed(() => {
  const c = data.value?.real_check
  return c && (c.questions?.length || c.triage) ? c : null
})
const grade = computed(() => data.value?.confidence?.grade || '')
const trust = computed(() => trustLines(data.value?.confidence))
const acrossLines = computed(() => {
  const d = data.value || {}
  const rows = [...(d.audiences?.leading || []).slice(0, 2), ...(d.audiences?.trailing || []).slice(0, 1),
    ...(d.messages?.leading || []).slice(0, 1), ...(d.objections || []).slice(0, 2)].map((r) => r.reading)
  const tr = d.track_record
  if (tr) rows.push(...(tr.shows || []).slice(0, 2))
  if (d.library?.win_rates?.length) rows.push(d.library.win_rates[0])
  if (d.norms?.reading) rows.push(d.norms.reading)
  return [...new Set(rows.filter(Boolean))].slice(0, 8)
})
const canExplain = computed(() => ['run_advice', 'workspace_advice'].includes(data.value?.kind))
const explainIdea = computed(() => {
  const d = data.value || {}
  const what = d.kind === 'workspace_advice' ? 'across my runs' : `for ${d.run}`
  return { id: 'explain', title: 'Explain in plain words', cost: 'spend', action: 'send', run: d.run || d.latest_run || '', prompt: `Explain the advice ${what} in plain words.` }
})
const actLabel = (i) => (chipAction(i) === 'fill' ? 'Start' : i.cost === 'spend' ? 'Plan it' : 'Do it')

async function load() {
  if (props.advice) return
  controller?.abort(); controller = new AbortController()
  loading.value = true; error.value = ''
  try {
    fetched.value = await fetchAdvice({ run: props.run, scope: props.scope, signal: controller.signal })
    emit('loaded', fetched.value)
  } catch (e) {
    if (e.name !== 'AbortError') error.value = e.message === 'Failed to fetch' ? 'The workspace is not answering. Check that it is running, then try again.' : (e.message || 'Could not read the advice.')
  } finally { loading.value = false }
}
onMounted(load)
watch(() => [props.run, props.scope], load)
onBeforeUnmount(() => controller?.abort())
</script>
<script>
let adviceSeq = 0
</script>

<style scoped>
.advice { margin: 12px 0; padding: 14px 16px; border: 1px solid var(--line); border-radius: 14px; background: var(--panel); color: var(--text); font-size: 13px; line-height: 1.55; max-width: 100%; overflow-wrap: anywhere; }
.advice-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
.advice-head svg { color: var(--accent); flex-shrink: 0; }
.advice-head h3 { margin: 0; font-size: 14px; font-weight: 650; flex: 1 1 auto; min-width: 0; }
.advice-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
.advice-loading { padding: 6px 0; }
.advice-error p { display: flex; gap: 8px; align-items: flex-start; margin: 0 0 8px; }
.advice-error svg { color: var(--no, #a94f58); flex-shrink: 0; margin-top: 3px; }
.advice-note { margin: 0 0 10px; color: var(--muted); }
.advice-best { padding: 12px 14px; border-radius: 12px; background: color-mix(in srgb, var(--accent) 8%, var(--panel)); border: 1px solid color-mix(in srgb, var(--accent) 30%, var(--line)); margin-bottom: 12px; }
.advice-kicker { font-size: 11px; font-weight: 650; letter-spacing: .02em; text-transform: uppercase; color: color-mix(in srgb, var(--accent) 70%, var(--text)); }
.advice-best-title { margin: 2px 0 0; font-size: 15px; font-weight: 650; }
.advice-why { margin: 4px 0 0; color: var(--muted); }
.advice-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
.advice-actions button, .advice-error button, .advice :deep(.fx-empty__actions) button { display: inline-flex; align-items: center; gap: 6px; padding: 7px 14px; min-height: 36px; border: 1px solid var(--line); border-radius: 9px; background: var(--panel); color: var(--text); font: inherit; font-size: 12px; font-weight: 550; cursor: pointer; }
.advice-actions button small, .advice :deep(.fx-empty__actions) button small { font-size: 11px; font-weight: 500; opacity: .85; }
.advice button.advice-primary { background: var(--accent); border-color: var(--accent); color: var(--primary-foreground, #fff); }
.advice button:disabled { opacity: .55; cursor: not-allowed; }
.advice button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.advice-cols { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.advice-sec { margin-top: 12px; }
.advice-cols .advice-sec { margin-top: 0; }
.advice-sec h4 { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin: 0 0 6px; font-size: 12px; font-weight: 650; }
.advice-sec h4 svg { color: var(--muted); }
.advice-list, .advice-ideas, .advice-plain { margin: 0; padding: 0; list-style: none; display: grid; gap: 6px; }
.advice-plain { padding-left: 18px; list-style: disc; gap: 3px; color: var(--text); }
ol.advice-plain { list-style: decimal; }
.advice-list li { display: grid; gap: 1px; padding: 7px 10px; border-radius: 10px; background: var(--panel-2); }
.advice-area { font-size: 11px; color: var(--muted); }
.advice-item { display: flex; gap: 8px; justify-content: space-between; align-items: baseline; }
.advice-item b { font-weight: 600; min-width: 0; }
.advice-val { flex-shrink: 0; font-weight: 650; font-variant-numeric: tabular-nums; }
.advice-detail { display: block; color: var(--muted); font-size: 12px; }
.advice-ideas li { display: flex; gap: 10px; align-items: center; justify-content: space-between; padding: 7px 0; border-top: 1px solid var(--line); }
.advice-ideas li:first-child { border-top: 0; padding-top: 0; }
.advice-idea-text { min-width: 0; display: grid; }
.advice-cost { flex-shrink: 0; padding: 5px 10px; min-height: 32px; border-radius: 999px; border: 1px solid var(--line); background: var(--panel); color: var(--text); font: inherit; font-size: 11px; font-weight: 600; cursor: pointer; white-space: nowrap; }
.advice-cost.free { border-color: color-mix(in srgb, var(--yes, #347556) 45%, var(--line)); color: color-mix(in srgb, var(--yes, #347556) 75%, var(--text)); }
.advice-cost.spend { border-color: color-mix(in srgb, var(--accent) 45%, var(--line)); }
.advice-grade { margin-left: auto; font-weight: 600; font-size: 11px; padding: 1px 8px; border-radius: 999px; background: var(--panel-2); color: var(--text); }
.advice-foot { margin-top: 12px; }
@media (max-width: 600px) {
  .advice { padding: 12px; }
  .advice-cols { grid-template-columns: 1fr; }
  .advice-ideas li { flex-direction: column; align-items: stretch; }
  .advice-cost { align-self: flex-start; }
  .advice-grade { margin-left: 0; }
}
@media (pointer: coarse), (max-width: 600px) { .advice button { min-height: 44px; } }
</style>
