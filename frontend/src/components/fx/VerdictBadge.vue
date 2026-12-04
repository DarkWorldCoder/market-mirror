<!--
  Own wrapper (MarketMirror, AGPL-3.0): the go / iterate / no-go verdict as a badge in the verdict tokens, with an
  icon and words so colour is never the only cue. `highlight` adds a BorderBeam (ported from Magic UI, MIT) for the
  newest decision. Reads any saved decision string through workspace/charts.js decisionTone, like the rest of the app.
-->
<template>
  <span class="fx-verdict" :class="[`fx-verdict--${tone}`, `fx-verdict--${size}`]">
    <BorderBeam v-if="highlight" :size="size === 'lg' ? 48 : 32" :duration="6" :border-width="1.5" :color-from="beamColor" color-to="var(--accent, #70530d)" />
    <svg class="fx-verdict__icon" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path v-if="tone === 'go'" d="M3.5 8.5l3 3 6-7" />
      <path v-else-if="tone === 'stop'" d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
      <path v-else d="M12.5 6.5A4.6 4.6 0 0 0 4 5.2M3.5 9.5A4.6 4.6 0 0 0 12 10.8M4 2.5v2.8h2.8M12 13.5v-2.8H9.2" />
    </svg>
    <span class="fx-verdict__text">{{ text }}</span>
    <span v-if="simulated" class="fx-verdict__note">simulated</span>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import BorderBeam from './BorderBeam.vue'
import { decisionTone } from '../../workspace/charts.js'

const props = defineProps({
  decision: { type: String, default: '' },
  /** Override the shown words. */
  label: { type: String, default: '' },
  size: { type: String, default: 'md' },
  highlight: { type: Boolean, default: false },
  simulated: { type: Boolean, default: false },
})
const tone = computed(() => decisionTone(props.decision))
const text = computed(() => props.label || { go: 'Go', stop: 'No go', iterate: 'Iterate' }[tone.value])
const beamColor = computed(() => ({ go: 'var(--yes, #347556)', stop: 'var(--no, #a94f58)', iterate: 'var(--maybe, #906d1c)' }[tone.value]))
</script>

<style scoped>
.fx-verdict {
  --fx-v: var(--maybe, #906d1c);
  position: relative; display: inline-flex; align-items: center; gap: 6px; max-width: 100%; white-space: nowrap;
  border-radius: 999px; padding: 0 10px 0 8px; height: 26px; font-size: 13px; font-weight: 650;
  color: color-mix(in srgb, var(--fx-v) 72%, var(--text, #242536));
  background: color-mix(in srgb, var(--fx-v) 11%, var(--panel, #fff));
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--fx-v) 30%, transparent);
}
.fx-verdict--go { --fx-v: var(--yes, #347556); }
.fx-verdict--stop { --fx-v: var(--no, #a94f58); }
.fx-verdict--sm { height: 22px; font-size: 12px; padding: 0 8px 0 6px; gap: 4px; }
.fx-verdict--lg { height: 38px; font-size: 17px; padding: 0 16px 0 12px; gap: 8px; }
.fx-verdict__icon { width: 1.05em; height: 1.05em; flex: none; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.fx-verdict__text { position: relative; }
.fx-verdict__note { position: relative; font-size: .78em; font-weight: 500; opacity: .85; }
</style>
