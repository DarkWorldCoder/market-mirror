<template>
  <section v-if="runs.length" class="ovi-panel ovi-live" :aria-labelledby="headingId">
    <div class="ovi-head"><div><h2 :id="headingId" :aria-level="headingLevel === 2 ? undefined : headingLevel"><Radio :size="16" aria-hidden="true" />Live now</h2></div><InfoHint label="About live runs">Runs that are working right now. This updates every 10 seconds while something is running.</InfoHint></div>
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
import { onBeforeUnmount, ref, useId, watch } from 'vue'
import { Radio } from 'lucide-vue-next'
import { liveRunStatus } from '../../../workspace/liveRunStatus.js'
import { liveProgress, liveStage } from '../../../workspace/overviewInsights.js'
import AnimatedList from '../../fx/AnimatedList.vue'
import InfoHint from '../InfoHint.vue'

const props = defineProps({ runs: { type: Array, default: () => [] }, headingLevel: { type: Number, default: 2 } })
// [chat-inline] headingLevel: the level this panel's heading has where it is shown (4 inside a chat card)
const headingId = `ovi-live-heading-${useId()}`
const emit = defineEmits(['changed'])
const announcement = ref('')
// one shared poll per run (workspace/liveRunStatus.js): several panels on screen never poll a run twice
const store = liveRunStatus()
const statuses = store.statuses
const progress = (run) => liveProgress(statuses[run.name], run)
let stops = []
function onChange(e) {
  if (e.kind === 'stage') announcement.value = `${e.title} is now ${e.stage}`
  if (e.kind === 'finished') announcement.value = `${e.title} finished`
  if (e.kind === 'finished' || e.kind === 'done') emit('changed')
}
function stop() { for (const s of stops) s(); stops = [] }
watch(() => props.runs.map((r) => r.name).join('|'), () => {
  stop()
  stops = props.runs.map((run) => store.watch(run, onChange))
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
