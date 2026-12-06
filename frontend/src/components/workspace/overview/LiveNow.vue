<template>
  <section v-if="runs.length" class="ovi-panel ovi-live" :aria-labelledby="headingId">
    <div class="ovi-head"><div><h2 :id="headingId"><Radio :size="16" aria-hidden="true" />Live now</h2></div><InfoHint label="About live runs">Runs that are working right now. This updates every 10 seconds while something is running.</InfoHint></div>
    <p class="sr-only" aria-live="polite">{{ announcement }}</p>
    <!-- new runs slide in at the top; the polite announcement above already speaks the changes -->
    <AnimatedList :items="runs" item-key="name" class="ovi-live-list">
      <template #default="{ item: run }">
        <span class="ovi-live-dot" aria-hidden="true"></span>
        <ChatRunLink :run="run.name" :title="run.title || run.name">{{ run.title || run.name }}</ChatRunLink>
        <span class="ovi-live-stage">{{ liveStage(statuses[run.name], run) }}</span>
        <progress v-if="progress(run) !== null" :value="progress(run)" max="100" :aria-label="`${run.title || run.name} progress`"></progress>
      </template>
    </AnimatedList>
  </section>
</template>

<script setup>
import ChatRunLink from '../chat/ChatRunLink.vue'
import { onBeforeUnmount, reactive, ref, useId, watch } from 'vue'
import { Radio } from 'lucide-vue-next'
import { api } from '../../../workspace/api.js'
import { liveProgress, liveStage, stillRunning } from '../../../workspace/overviewInsights.js'
import AnimatedList from '../../fx/AnimatedList.vue'
import InfoHint from '../InfoHint.vue'

const props = defineProps({ runs: { type: Array, default: () => [] } })
const headingId = `ovi-live-heading-${useId()}`
const emit = defineEmits(['changed'])
const statuses = reactive({})
const announcement = ref('')
const progress = (run) => liveProgress(statuses[run.name], run)
let timer = null, busy = false

async function poll() {
  if (busy || document.hidden || !props.runs.length) return
  busy = true
  let finished = false
  const changes = []
  try {
    await Promise.all(props.runs.map(async (run) => {
      try {
        const s = await api(`/api/runs/${encodeURIComponent(run.name)}/status`)
        const before = statuses[run.name]
        statuses[run.name] = s
        if (before && liveStage(before, run) !== liveStage(s, run)) changes.push(`${run.title || run.name} is now ${liveStage(s, run)}`)
        if (before && stillRunning(before) && !stillRunning(s)) {
          changes.push(`${run.title || run.name} finished`)
          window.dispatchEvent(new CustomEvent('mm-run-finished', { detail: { name: run.name, title: run.title || run.name } }))
        }
        if (!stillRunning(s)) finished = true
      } catch { /* keep the last known stage; the next poll retries */ }
    }))
  } finally {
    busy = false
  }
  if (changes.length) announcement.value = changes.join('. ')
  if (finished) emit('changed')
}
function stop() { if (timer) { clearInterval(timer); timer = null } }
watch(() => props.runs.map((r) => r.name).join('|'), (names) => {
  stop()
  if (names) { poll(); timer = setInterval(poll, 10000) }
}, { immediate: true })
onBeforeUnmount(stop)
</script>

<style scoped>
/* [chat-inline] in the chat a run link is a button (ChatRunLink): the same look as the page's link */
.ovi-live-list .chat-run-link { min-width: 0; color: var(--text); font-weight: 550; overflow-wrap: anywhere; text-align: left; }
.ovi-live-list .chat-run-link:hover { color: var(--accent); }
/* rows are separated by their own top border, so no extra gap between list items */
.ovi-live-list.fx-list { gap: 0; }
</style>
