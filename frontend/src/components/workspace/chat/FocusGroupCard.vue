<template>
  <!-- A finished focus group, in the chat: topic, the people with their private verdict before and after the
       discussion, the shift, whether opinions converged, and themes with quotes checked against the transcript. -->
  <section class="fgc" :aria-labelledby="`${uid}-title`" :aria-busy="loading ? 'true' : undefined">
    <header class="fgc-head">
      <div class="fgc-title">
        <span class="fgc-kicker"><UsersRound :size="13" aria-hidden="true" />Focus group</span>
        <h3 :id="`${uid}-title`">{{ view.topic }}</h3>
      </div>
      <InfoHint label="About this focus group" :theme="theme">Saved people from the run talk with a moderator. Each gives a private verdict before and after, so you can see how much the group moved them. A model plays every person.</InfoHint>
    </header>

    <div v-if="loading" class="fgc-body"><ShimmerSkeleton :lines="4" /></div>
    <p v-else-if="error" class="fgc-body fgc-error" role="alert">{{ error }} <button type="button" class="fgc-link" @click="load">Try again</button></p>
    <div v-else class="fgc-body">
      <ol v-if="view.questions.length" class="fgc-questions" aria-label="Questions the moderator asked">
        <li v-for="q in view.questions" :key="q">{{ q }}</li>
      </ol>

      <div v-if="view.shift" class="fgc-shift" role="group" aria-label="How the private verdicts moved">
        <div><b>{{ shiftText(view.shift) }}</b><span>average private verdict, before → after</span></div>
        <div><b>{{ view.shift.changed }} of {{ view.shift.n }}</b><span>changed their mind</span></div>
        <div :class="view.shift.converged ? 'warn' : 'ok'"><b>{{ view.shift.converged ? 'Converged' : 'Held their views' }}</b><span>{{ view.shift.converged ? 'trust the first, private answers more' : 'little pull from the group' }}</span></div>
      </div>

      <h4 v-if="view.people.length" class="fgc-sub">People</h4>
      <ul v-if="view.people.length" class="fgc-people">
        <li v-for="p in shownPeople" :key="p.id">
          <span class="fgc-pid">{{ p.id }}</span>
          <span class="fgc-seg">{{ p.segment || 'No segment' }}</span>
          <span class="fgc-verdicts"><span>{{ p.before || '–' }}</span><component :is="p.move === 'up' ? ArrowUpRight : p.move === 'down' ? ArrowDownRight : ArrowRight" :size="14" :class="`mv-${p.move || 'same'}`" aria-hidden="true" /><span class="sr-only">{{ p.move === 'up' ? 'moved up to' : p.move === 'down' ? 'moved down to' : 'stayed at' }}</span><b>{{ p.after || '–' }}</b></span>
          <button v-if="nav && run && p.agentId != null" type="button" class="fgc-link fgc-ask" @click="nav.askPerson(run, { id: p.agentId, name: `${p.id} (${p.segment || 'focus group'})`, segment: p.segment })">Ask {{ p.id }}</button>
          <p v-if="p.afterText" class="fgc-why">{{ p.afterText }}</p>
        </li>
      </ul>
      <button v-if="view.people.length > 6" type="button" class="fgc-link" :aria-expanded="allPeople" @click="allPeople = !allPeople">{{ allPeople ? 'Show fewer people' : `Show all ${view.people.length} people` }}</button>

      <h4 v-if="view.themes.length" class="fgc-sub">Themes</h4>
      <ul v-if="view.themes.length" class="fgc-themes">
        <li v-for="t in view.themes" :key="t.title" :class="t.tone">
          <b>{{ t.title }}</b><span class="fgc-tone">{{ t.tone }}</span><small v-if="t.who.length">{{ t.who.join(', ') }}</small>
          <blockquote v-if="t.quote">“{{ t.quote }}”</blockquote>
        </li>
      </ul>
      <p v-if="!view.people.length && !view.themes.length && !view.shift" class="fgc-empty">This focus group saved no verdicts or themes.</p>

      <details v-if="view.transcript.length" class="fgc-transcript">
        <summary>Transcript ({{ view.transcript.length }} lines)</summary>
        <p v-for="(t, i) in view.transcript" :key="i" :class="{ mod: t.moderator }"><b>{{ t.speaker }}</b><small v-if="t.segment"> · {{ t.segment }}</small>: {{ t.text }}</p>
      </details>
    </div>

    <footer class="fgc-actions" aria-label="Follow-ups">
      <button type="button" :disabled="!nav || !run" @click="nav.focusGroup(run)"><UsersRound :size="15" aria-hidden="true" />Run another focus group</button>
      <button type="button" :disabled="!nav || !run" @click="nav.openRun(run, 'people')"><MessageCircleQuestion :size="15" aria-hidden="true" />Ask one person</button>
      <button type="button" :disabled="!nav || !run" @click="nav.openRun(run, 'results')"><FileChartColumn :size="15" aria-hidden="true" />Open the run here</button>
    </footer>
  </section>
</template>

<script setup>
import { computed, ref, useId, watch } from 'vue'
import { ArrowDownRight, ArrowRight, ArrowUpRight, FileChartColumn, MessageCircleQuestion, UsersRound } from 'lucide-vue-next'
import InfoHint from '../InfoHint.vue'
import ShimmerSkeleton from '../../fx/ShimmerSkeleton.vue'
import { api } from '../../../workspace/api.js'
import { useChatNav } from '../../../workspace/chatNav.js'
import { focusGroupView, shiftText } from '../../../workspace/focusGroup.js'

const props = defineProps({ artifact: { type: Object, required: true }, theme: { type: String, default: 'light' } })
const nav = useChatNav()
const uid = useId()
const run = computed(() => String(props.artifact.run || ''))
const data = ref(null), loading = ref(false), error = ref('')
const view = computed(() => focusGroupView(data.value, props.artifact))
const allPeople = ref(false)
const shownPeople = computed(() => (allPeople.value ? view.value.people : view.value.people.slice(0, 6)))

let ticket = 0
async function load() {
  if (!run.value) return
  const mine = ++ticket
  loading.value = true; error.value = ''
  try {
    const fg = await api(`/api/runs/${encodeURIComponent(run.value)}/files/focus_group.json`)
    if (mine === ticket) data.value = fg
  } catch (e) {
    // the summary from the chat still shows; only say so when there is nothing else to show
    if (mine === ticket && !props.artifact.shift) error.value = /404|not found/i.test(e.message || '') ? 'This run has no saved focus group yet.' : `Could not open the focus group: ${e.message}`
  } finally { if (mine === ticket) loading.value = false }
}
watch(run, load, { immediate: true })
</script>

<style scoped>
.fgc { margin-top: 12px; border: 1px solid var(--line); border-radius: 16px; background: var(--panel); min-width: 0; overflow: hidden; }
.fgc-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; padding: 14px 16px 0; }
.fgc-title { min-width: 0; }
.fgc-kicker { display: inline-flex; align-items: center; gap: 5px; font-size: 11px; font-weight: 550; color: var(--muted); }
.fgc-title h3 { margin: 4px 0 0; font-size: 15px; font-weight: 600; line-height: 1.4; overflow-wrap: anywhere; }
.fgc-body { padding: 12px 16px 6px; min-width: 0; }
.fgc-error, .fgc-empty { font-size: 12.5px; color: var(--muted); }
.fgc-questions { margin: 0 0 12px; padding-left: 20px; font-size: 12.5px; color: var(--muted); display: grid; gap: 3px; overflow-wrap: anywhere; }
.fgc-shift { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-bottom: 14px; }
.fgc-shift > div { display: grid; gap: 2px; padding: 9px 12px; border-radius: 11px; background: var(--panel-2); min-width: 0; }
.fgc-shift b { font-size: 15px; font-weight: 650; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.fgc-shift span { font-size: 11.5px; color: var(--muted); }
.fgc-shift .warn b { color: color-mix(in srgb, var(--maybe, #906d1c) 70%, var(--text)); }
.fgc-shift .ok b { color: color-mix(in srgb, var(--yes, #347556) 70%, var(--text)); }
.fgc-sub { margin: 4px 0 8px; font-size: 12px; font-weight: 600; color: var(--muted); }
.fgc-people, .fgc-themes { list-style: none; margin: 0 0 12px; padding: 0; display: grid; gap: 6px; }
.fgc-people li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; align-items: center; gap: 4px 10px; padding: 8px 12px; border: 1px solid var(--line); border-radius: 10px; font-size: 12.5px; }
.fgc-pid { font-weight: 650; }
.fgc-seg { color: var(--muted); overflow-wrap: anywhere; }
.fgc-verdicts { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
.mv-up { color: var(--yes, #347556); }
.mv-down { color: var(--no, #a94f58); }
.mv-same { color: var(--muted); }
.fgc-why { grid-column: 1 / -1; margin: 2px 0 0; font-size: 12px; color: var(--muted); line-height: 1.55; overflow-wrap: anywhere; }
.fgc-themes li { padding: 9px 12px; border-left: 3px solid var(--line); background: var(--panel-2); border-radius: 0 10px 10px 0; font-size: 12.5px; }
.fgc-themes li.positive { border-left-color: var(--yes, #347556); }
.fgc-themes li.negative { border-left-color: var(--no, #a94f58); }
.fgc-themes li.mixed { border-left-color: var(--maybe, #906d1c); }
.fgc-themes b { font-weight: 600; margin-right: 6px; }
.fgc-tone { font-size: 11px; color: var(--muted); margin-right: 6px; }
.fgc-themes small { font-size: 11px; color: var(--muted); }
.fgc-themes blockquote { margin: 5px 0 0; font-size: 12.5px; line-height: 1.6; overflow-wrap: anywhere; }
.fgc-transcript { margin: 4px 0 10px; font-size: 12.5px; }
.fgc-transcript summary { min-height: 32px; display: flex; align-items: center; cursor: pointer; color: var(--muted); }
.fgc-transcript p { margin: 6px 0; line-height: 1.6; overflow-wrap: anywhere; }
.fgc-transcript p.mod { color: var(--muted); }
.fgc-link { min-height: 32px; padding: 0; border: 0; background: none; color: var(--accent); font: inherit; font-size: 12.5px; font-weight: 550; cursor: pointer; }
.fgc-actions { display: flex; flex-wrap: wrap; gap: 6px; padding: 12px 16px 14px; border-top: 1px solid var(--line); }
.fgc-actions button { display: inline-flex; align-items: center; gap: 6px; min-height: 34px; padding: 6px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel); color: var(--text); font: inherit; font-size: 12.5px; font-weight: 500; cursor: pointer; }
.fgc-actions button:hover:not(:disabled) { background: var(--panel-2); }
.fgc-actions button:disabled { opacity: .5; cursor: not-allowed; }
.fgc-actions svg { color: var(--muted); }
.fgc-actions button:focus-visible, .fgc-link:focus-visible, .fgc-transcript summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
@media (max-width: 600px) {
  .fgc-head, .fgc-body { padding-inline: 14px; }
  .fgc-shift { grid-template-columns: minmax(0, 1fr); }
  .fgc-people li { grid-template-columns: auto minmax(0, 1fr); }
  .fgc-verdicts, .fgc-ask { grid-column: 1 / -1; }
  .fgc-actions { padding-inline: 14px; display: grid; grid-template-columns: minmax(0, 1fr); }
  .fgc-actions button { min-height: 44px; justify-content: center; }
}
</style>
