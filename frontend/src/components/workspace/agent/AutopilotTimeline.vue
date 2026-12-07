<template>
  <section class="agent-card ap-timeline" :aria-label="`Autopilot: ${statusLabel(plan.status)}`">
    <header>
      <Plane :size="16" aria-hidden="true" />
      <b>Autopilot</b>
      <span class="ap-status" :data-status="plan.status" role="status">{{ plan.pausing ? 'Pausing after this step' : statusLabel(plan.status) }}</span>
      <InfoHint label="About this run" :theme="theme"><span v-for="t in tips" :key="t" class="ap-tip-line">{{ t }}</span></InfoHint>
    </header>
    <p class="ap-goal">{{ plan.goal }}</p>

    <div class="ap-meter" :data-tone="spend.tone">
      <div class="ap-meter-head"><span>Estimated spend</span><b>{{ spend.label }}</b></div>
      <div class="ap-meter-bar" role="progressbar" :aria-valuenow="Number(spend.value.toFixed(2))" aria-valuemin="0"
           :aria-valuemax="spend.max" :aria-valuetext="spend.label" aria-label="Estimated spend against the cap">
        <span :style="{ width: spend.pct + '%' }" />
      </div>
    </div>

    <ol class="ap-steps">
      <li v-for="s in plan.steps" :key="s.id" :data-status="s.status" :aria-current="s.status === 'running' ? 'step' : undefined">
        <span class="ap-icon" aria-hidden="true">
          <LoaderCircle v-if="s.status === 'running'" :size="15" class="ap-spin" />
          <CircleCheck v-else-if="s.status === 'done'" :size="15" />
          <CircleX v-else-if="s.status === 'failed'" :size="15" />
          <CircleSlash v-else-if="s.status === 'skipped'" :size="15" />
          <Circle v-else :size="15" />
        </span>
        <div class="ap-step-body">
          <div class="ap-step-line">
            <b>{{ s.n }}. {{ s.label }}</b>
            <span class="ap-chip">{{ s.phase }}</span>
            <span class="ap-chip" :data-cost="s.cost">{{ costLabel(s.cost) }}</span>
            <span class="ap-sr">{{ stepLabel(s.status) }}</span>
          </div>
          <p v-if="s.note" class="ap-note">{{ s.note }}</p>
        </div>
      </li>
    </ol>

    <div v-if="plan.status === 'paused' && plan.pause" class="ap-pause" role="alert">
      <p>{{ plan.pause.kind === 'team_cap' ? `Autopilot can't spend in team mode yet, so “${pausedLabel}” can only be skipped. Skip it, or stop?` : plan.pause.message }}</p>
      <label v-if="options.some((o) => o.needsCap)" class="agent-cap">New cap (US dollars)
        <input v-model="newCap" type="number" min="0.01" :max="MAX_CAP" step="0.5" inputmode="decimal" :disabled="busy" />
        <span v-if="capProblem" class="agent-tool-error">{{ capProblem }}</span>
      </label>
      <div class="agent-options">
        <button v-for="o in options" :key="o.id" type="button" :class="{ primary: o.primary }"
                :disabled="busy || (o.needsCap && !!capProblem)" @click="choose(o)">{{ o.label }}</button>
      </div>
    </div>

    <div v-if="!ended" class="ap-controls" role="group" aria-label="Autopilot controls">
      <button v-if="plan.status === 'running' && !plan.pausing" type="button" :disabled="busy" @click="emit('act', { kind: 'pause' })"><Pause :size="14" aria-hidden="true" />Pause</button>
      <button v-if="plan.status === 'paused' && plan.pause?.kind === 'user'" type="button" class="primary" :disabled="busy" @click="emit('act', { kind: 'resume', decision: 'resume' })"><Play :size="14" aria-hidden="true" />Resume</button>
      <button v-if="canChange" type="button" :disabled="busy" @click="emit('act', { kind: 'change' })"><ListOrdered :size="14" aria-hidden="true" />Change plan</button>
      <template v-if="!confirmStop">
        <button type="button" class="ap-stop" :disabled="busy" @click="confirmStop = true"><Square :size="14" aria-hidden="true" />Stop</button>
      </template>
      <span v-else class="ap-confirm" role="group" aria-label="Confirm stop">
        <span>Stop for good? Running jobs are cancelled.</span>
        <button ref="yesStop" type="button" class="ap-stop" :disabled="busy" @click="confirmStop = false; emit('act', { kind: 'stop' })">Yes, stop</button>
        <button type="button" :disabled="busy" @click="confirmStop = false">Keep going</button>
      </span>
    </div>

    <div v-if="ended && plan.cap_liftable" class="ap-pause" role="status">
      <p>This stopped plan still holds a spending cap, so model calls on this server stay blocked until its job ends.</p>
      <div v-if="!confirmLift" class="agent-options">
        <button type="button" class="primary" :disabled="busy" @click="confirmLift = true">Lift the cap</button>
      </div>
      <span v-else class="ap-confirm" role="group" aria-label="Confirm lifting the cap">
        <span>Lift it now? A job that is still running could then spend without a cap.</span>
        <button ref="yesLift" type="button" class="primary" :disabled="busy" @click="confirmLift = false; emit('act', { kind: 'lift' })">Yes, lift it</button>
        <button type="button" :disabled="busy" @click="confirmLift = false">Keep it</button>
      </span>
    </div>

    <details v-if="plan.events?.length" class="ap-events">
      <summary>Activity ({{ plan.events.length }})</summary>
      <ol>
        <li v-for="(e, i) in plan.events.slice().reverse()" :key="i"><time>{{ clock(e.at) }}</time> {{ e.text }}</li>
      </ol>
    </details>
  </section>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Circle, CircleCheck, CircleSlash, CircleX, ListOrdered, LoaderCircle, Pause, Plane, Play, Square } from 'lucide-vue-next'
import InfoHint from '../InfoHint.vue'
import { MAX_CAP, capError, costLabel, isEnded, meter, pauseOptions, statusLabel, stepLabel } from '../../../workspace/autopilot.js'

const props = defineProps({ plan: { type: Object, required: true }, busy: Boolean, theme: { type: String, default: 'light' } })
const emit = defineEmits(['act'])
const confirmStop = ref(false), yesStop = ref(null), confirmLift = ref(false), yesLift = ref(null)
const newCap = ref(props.plan.pause?.suggested_cap ?? '')
watch(() => props.plan.pause?.suggested_cap, (v) => { if (v != null) newCap.value = v })
watch(confirmStop, async (on) => { if (on) { await nextTick(); yesStop.value?.focus() } })
watch(confirmLift, async (on) => { if (on) { await nextTick(); yesLift.value?.focus() } })

const ended = computed(() => isEnded(props.plan))
const spend = computed(() => meter(props.plan.spent_usd, props.plan.cap_usd))
const options = computed(() => pauseOptions(props.plan.pause))
const canChange = computed(() => props.plan.status === 'paused' || (props.plan.status === 'running' && !props.plan.steps.some((s) => s.status === 'running')))
const capProblem = computed(() => capError(newCap.value, { above: props.plan.cap_usd }))
const pausedLabel = computed(() => props.plan.steps.find((s) => s.id === props.plan.pause?.step)?.label || 'this step')
// the notes behind the (i): how the cap works, fallbacks used, steps added, the team-mode reason
const tips = computed(() => {
  const p = props.plan
  const out = ['Model calls stop at the cap, even in the middle of a step. A call already running finishes, so the spend can pass the cap by about one call.']
  for (const s of p.steps) {
    if (s.used_fallback) out.push(`Step ${s.n} used its approved fallback on the second try.`)
    if (s.added_by === 'adapt') out.push(`Step ${s.n} was added from an earlier result, within your cap.`)
  }
  if (p.pause?.kind === 'team_cap') out.push(p.pause.message)
  if (p.cap_stuck) out.push(p.cap_stuck)
  for (const s of p.steps) {
    if (s.spent_is_estimate) out.push(`The spend of step ${s.n} is an estimate: its cap was lifted before its ledger figure could be read.`)
  }
  if (p.simulated) out.push('Results come from simulated buyers.')
  return out
})

function choose(o) {
  if (o.id === 'stop') { confirmStop.value = true; return }
  emit('act', { kind: 'resume', decision: o.id, ...(o.needsCap ? { capUsd: newCap.value } : {}) })
}
function clock(at) {
  try { return new Date(at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) } catch { return '' }
}
</script>

<style scoped src="./agent-cards.css"></style>
<style scoped src="./autopilot.css"></style>
