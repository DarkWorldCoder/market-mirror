<template>
  <!-- The one pending state of an answer: the assistant header (when the message has none yet) and a single status
       line that updates. Steps, when there are any, sit behind a small disclosure on the same line. -->
  <div class="pending-answer">
    <div v-if="header" class="pa-label"><MarketMirrorLogo class="pa-mark" :size="23" />MarketMirror</div>
    <div class="pa-line">
      <span class="pa-spinner" aria-hidden="true"></span>
      <span class="pa-status" role="status" aria-live="polite">{{ status }}</span>
      <details v-if="steps.length" class="pa-steps">
        <summary>{{ steps.length }} {{ steps.length === 1 ? 'step' : 'steps' }}</summary>
        <ol>
          <li v-for="s in steps" :key="s.key" :class="s.status">
            <Check v-if="s.status === 'completed'" :size="13" aria-hidden="true" />
            <CircleAlert v-else-if="s.status === 'failed'" :size="13" aria-hidden="true" />
            <span v-else class="pa-dot" aria-hidden="true"></span>
            <span>{{ s.label || s.role || s.tool }}<small v-if="s.model"> · {{ s.model }}</small><span v-if="s.summary" class="pa-summary">{{ s.summary }}</span></span>
          </li>
        </ol>
      </details>
    </div>
  </div>
</template>

<script setup>
import { Check, CircleAlert } from 'lucide-vue-next'
import MarketMirrorLogo from '../../MarketMirrorLogo.vue'

defineProps({
  status: { type: String, default: 'Asking the model…' },
  header: { type: Boolean, default: false },
  steps: { type: Array, default: () => [] }
})
</script>

<style scoped>
.pending-answer { min-width: 0; }
.pa-label { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; font-size: 12px; font-weight: 550; }
.pa-mark { width: 25px; height: 25px; color: var(--text); flex-shrink: 0; }
.pa-line { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; min-height: 24px; font-size: 13px; color: var(--muted); }
.pa-status { min-width: 0; overflow-wrap: anywhere; }
.pa-spinner { width: 14px; height: 14px; flex-shrink: 0; border-radius: 50%; border: 2px solid color-mix(in srgb, var(--accent) 25%, transparent); border-top-color: var(--accent); animation: pa-spin .9s linear infinite; }
.pa-steps { font-size: 12px; }
.pa-steps > summary { cursor: pointer; color: var(--muted); text-decoration: underline; text-decoration-color: var(--line); text-underline-offset: 3px; list-style: none; border-radius: 4px; }
.pa-steps > summary::-webkit-details-marker { display: none; }
.pa-steps > summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.pa-steps[open] { flex-basis: 100%; }
.pa-steps ol { list-style: none; margin: 8px 0 0; padding: 0; display: grid; gap: 6px; }
.pa-steps li { display: flex; align-items: flex-start; gap: 8px; line-height: 1.55; }
.pa-steps li > svg, .pa-dot { flex-shrink: 0; margin-top: 4px; }
.pa-dot { width: 7px; height: 7px; margin: 6px 3px 0; border-radius: 50%; background: var(--accent); }
.pa-steps small { color: var(--muted); }
.pa-summary { display: block; white-space: pre-wrap; }
@keyframes pa-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .pa-spinner { animation: none; border-color: var(--accent); border-top-color: var(--accent); opacity: .7; } }
</style>
