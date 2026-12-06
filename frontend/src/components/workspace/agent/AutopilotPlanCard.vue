<template>
  <div class="ap-wrap">
    <LoadingSkeleton v-if="!plan && !loadError" :lines="3" label="Loading the Autopilot plan" />
    <p v-else-if="!plan" class="agent-tool-error" role="alert">{{ loadError }} <button type="button" class="ap-link" @click="load()">Try again</button></p>

    <template v-else>
      <!-- 1. missing inputs: one form, the same card the chat agent uses -->
      <MissingInputsCard v-if="plan.status === 'needs_input'" :key="`inputs-${plan.revision}`" :card="inputCard(plan)" :busy="acting" @answer="answerInputs" />

      <!-- 2. the plan and its single approval -->
      <section v-if="(plan.status === 'awaiting_approval' || plan.status === 'needs_input') && !editing" class="agent-card agent-approval spend ap-plan" aria-label="Autopilot plan">
        <header><Plane :size="16" aria-hidden="true" /><b>Autopilot plan</b><span class="ap-status" :data-status="plan.status">{{ plan.approval?.superseded_at ? 'Needs your approval again' : statusLabel(plan.status) }}</span>
          <InfoHint label="About this plan" :theme="theme"><span v-for="t in planTips" :key="t" class="ap-tip-line">{{ t }}</span></InfoHint>
        </header>
        <p class="ap-goal">{{ plan.goal }}</p>
        <p v-if="plan.summary_line" class="ap-summary-line">{{ plan.summary_line }}</p>

        <ol class="ap-plan-steps">
          <li v-for="s in waiting" :key="s.id">
            <div class="ap-step-line">
              <b>{{ s.n }}. {{ s.label }}</b>
              <span class="ap-chip">{{ s.phase }}</span>
              <span class="ap-chip" :data-cost="s.cost">{{ costLabel(s.cost) }}</span>
            </div>
            <p v-if="stepLine(s)" class="ap-note">{{ stepLine(s) }}</p>
          </li>
        </ol>

        <template v-if="plan.status === 'awaiting_approval'">
          <dl class="agent-spend">
            <div><dt>Steps</dt><dd>{{ totals.steps }}</dd></div>
            <div><dt>Model calls</dt><dd>{{ totals.spendSteps ? totals.calls : 0 }}</dd></div>
            <div><dt>Estimated cost</dt><dd>{{ money(totals.usd) }}</dd></div>
          </dl>
          <label class="agent-cap">Spending cap (US dollars)
            <input v-model="cap" type="number" min="0" :max="MAX_CAP" step="0.5" inputmode="decimal" :disabled="acting" />
            <span v-if="capProblem" class="agent-tool-error" role="alert">{{ capProblem }}</span>
          </label>
          <label v-if="totals.outsideSteps" class="ap-check">
            <input v-model="allowOutside" type="checkbox" :disabled="acting" />
            <span>Allow contacting outside sites ({{ totals.outsideSteps }} {{ totals.outsideSteps === 1 ? 'step' : 'steps' }})</span>
          </label>
          <div class="agent-options">
            <button type="button" class="primary" :disabled="acting || !!capProblem" @click="approve">Approve and run</button>
            <button type="button" :disabled="acting" @click="openEditor">Change plan</button>
            <button type="button" :disabled="acting" @click="act({ kind: 'stop' })">Cancel</button>
          </div>
        </template>
      </section>

      <!-- 3-4. the live timeline and its controls -->
      <AutopilotTimeline v-if="started && !editing" :plan="plan" :busy="acting" :theme="theme" @act="act" />
      <section v-if="editing" class="agent-card ap-plan" aria-label="Change the remaining steps">
        <header><ListOrdered :size="16" aria-hidden="true" /><b>Change the remaining steps</b>
          <InfoHint label="About changing the plan" :theme="theme">Remove steps or change how many people a test creates. A plan that costs more needs your approval again; a new step that spends asks when it is reached.</InfoHint>
        </header>
        <form class="ap-editor" @submit.prevent="saveChange">
          <ol v-if="rows.length" class="ap-plan-steps">
            <li v-for="r in rows" :key="r.id" :class="{ removed: r.remove }">
              <div class="ap-step-line"><b>{{ r.label }}</b><span class="ap-chip">{{ r.phase }}</span><span class="ap-chip" :data-cost="r.cost">{{ costLabel(r.cost) }}</span></div>
              <div class="ap-edit-row">
                <label v-if="r.tool === 'market_test' && !r.remove" class="ap-people">People
                  <input v-model="r.people" type="number" min="1" max="500" inputmode="numeric" :disabled="acting" />
                </label>
                <button type="button" :disabled="acting" :aria-pressed="r.remove ? 'true' : 'false'" @click="r.remove = !r.remove">{{ r.remove ? 'Keep this step' : 'Remove this step' }}</button>
              </div>
            </li>
          </ol>
          <p v-else class="ap-summary-line">No steps are left to change.</p>
          <div class="agent-actions">
            <button type="submit" class="primary" :disabled="acting">Save changes</button>
            <button type="button" :disabled="acting" @click="editing = false">Cancel</button>
          </div>
        </form>
      </section>

      <!-- 5. the summary, with the run card -->
      <section v-if="plan.summary" class="ap-summary" aria-label="Autopilot summary">
        <MarkdownText :text="plan.summary.text" />
        <RunChatCard v-if="plan.summary.run" :name="plan.summary.run" initial-tab="results" :runs="runs" :theme="theme" @action="(a) => emit('run-action', a)" @loaded="(d) => emit('run-loaded', d)" />
        <!-- [routing] 2-3 follow-ups: advise when registered, the saved summary otherwise -->
        <div v-if="plan.summary.run && plan.summary.follow_ups?.length" class="ap-followups" role="group" aria-label="Follow-ups">
          <button v-for="f in plan.summary.follow_ups" :key="f" type="button" @click="emit('run-action', { type: 'agent-prompt', run: plan.summary.run, prompt: f })">{{ f }}</button>
        </div>
      </section>

      <p v-if="actionError" class="agent-tool-error" role="alert">{{ actionError }}</p>
    </template>
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import { ListOrdered, Plane } from 'lucide-vue-next'
import MissingInputsCard from './MissingInputsCard.vue'
import AutopilotTimeline from './AutopilotTimeline.vue'
import InfoHint from '../InfoHint.vue'
import MarkdownText from '../MarkdownText.vue'
import LoadingSkeleton from '../LoadingSkeleton.vue'
import {
  MAX_CAP, approvePlan, capError, changePlan, changeSteps, costLabel, editableSteps, getPlan, inputCard, mergePoll,
  money, pausePlan, planTotals, pollDelay, resumePlan, statusLabel, stepCost, stopPlan, submitInputs
} from '../../../workspace/autopilot.js'
const RunChatCard = defineAsyncComponent(() => import('../RunChatCard.vue'))

const props = defineProps({ planId: { type: String, required: true }, runs: { type: Array, default: () => [] }, theme: { type: String, default: 'light' } })
const emit = defineEmits(['run-action', 'run-loaded', 'follow-ups'])

const plan = ref(null), loadError = ref(''), actionError = ref(''), acting = ref(false)
const cap = ref(''), allowOutside = ref(false), editing = ref(false), rows = ref([])
let timer = null, failures = 0, alive = true

const waiting = computed(() => (plan.value?.steps || []).filter((s) => s.status === 'waiting'))
const totals = computed(() => planTotals(plan.value))
const started = computed(() => plan.value && !['needs_input', 'awaiting_approval'].includes(plan.value.status))
const capProblem = computed(() => capError(cap.value, { hasSpend: totals.value.spendSteps > 0, spent: plan.value?.spent_usd || 0 }))
watch(() => plan.value?.summary?.follow_ups, (v) => { if (v?.length) emit('follow-ups', v) }, { immediate: true }) // [routing] a "yes" starts the first one
watch(() => plan.value?.default_cap, (v) => { if (v != null && plan.value?.status === 'awaiting_approval') cap.value = v }, { immediate: true })

function show(next) {
  plan.value = mergePoll(plan.value, next)
  schedule()
}
function schedule() {
  clearTimeout(timer)
  const wait = pollDelay(plan.value, failures)
  if (wait != null && alive) timer = setTimeout(poll, wait)
}
async function poll() {
  if (!alive || !plan.value) return
  if (document.visibilityState === 'hidden') { schedule(); return }     // the server keeps running; we catch up later
  try { show(await getPlan(props.planId, plan.value.revision)); failures = 0 } catch { failures++; schedule() }
}
async function load() {
  loadError.value = ''
  try { show(await getPlan(props.planId)) } catch (e) { loadError.value = e.message || 'Could not load the plan.' }
}
load()
onBeforeUnmount(() => { alive = false; clearTimeout(timer) })

async function run(fn) {
  if (acting.value) return
  acting.value = true; actionError.value = ''
  try { show(await fn()) } catch (e) { actionError.value = e.message || 'That did not work. Try again.' } finally { acting.value = false }
}
function answerInputs({ answer }) {
  if (answer.cancel) return run(() => stopPlan(props.planId))
  return run(() => submitInputs(props.planId, answer.values))
}
function approve() {
  return run(() => approvePlan(props.planId, { revision: plan.value.revision, capUsd: cap.value, allowOutside: allowOutside.value }))
}
function openEditor() { rows.value = editableSteps(plan.value); editing.value = true }
async function saveChange() {
  await run(() => changePlan(props.planId, { revision: plan.value.revision, steps: changeSteps(rows.value) }))
  if (!actionError.value) editing.value = false
}
function act({ kind, decision, capUsd }) {
  if (kind === 'pause') return run(() => pausePlan(props.planId))
  if (kind === 'resume') return run(() => resumePlan(props.planId, { decision, capUsd }))
  if (kind === 'stop') return run(() => stopPlan(props.planId))
  if (kind === 'change') openEditor()
}
const capitalize = (s) => String(s || '').charAt(0).toUpperCase() + String(s || '').slice(1)
// what each step costs and why, on one visible line; everything else sits behind the (i)
function stepLine(s) {
  return [s.cost === 'spend' ? stepCost(s) : '', s.people ? `${s.people} people` : '', s.why].filter(Boolean).join(' · ')
}
const planTips = computed(() => {
  const p = plan.value
  if (!p) return []
  const t = totals.value
  const tips = ['The estimate uses a list price per call; the real cost depends on the model and prompt lengths.']
  if (!t.complete) tips.push('Some steps can only be priced once earlier steps finish.')
  tips.push('The default cap is the estimate plus 25%. Model calls stop at the cap, even in the middle of a step; a call already running finishes, so the spend can pass the cap by about one call.')
  tips.push('If a test creates fewer people than you asked for, Autopilot may add the missing people, within the cap.')
  tips.push('This approval covers only these steps and this cap. Anything else pauses and asks you first.')
  if (t.outsideSteps) tips.push('Steps that contact outside sites are skipped unless you allow it.')
  for (const s of waiting.value) {
    if (s.fallback) tips.push(`Step ${s.n}: if its first try fails, the second try changes ${s.fallback}.`)
    for (const n of s.outside_notes || []) tips.push(`Step ${s.n} ${n}.`)
  }
  tips.push(...(p.notes || []))
  if (p.simulated) tips.push('Results come from simulated buyers.')
  return [...new Set(tips)].map(capitalize)
})

</script>

<style scoped src="./agent-cards.css"></style>
<style scoped src="./autopilot.css"></style>
