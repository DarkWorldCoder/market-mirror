<!--
  Ported to Vue from Magic UI's Animated Circular Progress Bar
  (https://magicui.design/docs/components/animated-circular-progress-bar).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: role="meter" with value text for screen readers, tones from the verdict tokens, the arc fills when it is
  first seen (instantly under reduced motion), a centre slot, a fixed size so nothing shifts.
-->
<template>
  <div ref="root" class="fx-gauge" :class="`fx-gauge--${tone}`" role="meter" :aria-label="label" :aria-valuemin="min" :aria-valuemax="max" :aria-valuenow="value" :aria-valuetext="valueText" :style="{ '--fx-gauge-size': `${size}px` }">
    <svg viewBox="0 0 100 100" aria-hidden="true" focusable="false">
      <circle class="fx-gauge__track" cx="50" cy="50" r="45" :stroke-width="thickness" />
      <circle class="fx-gauge__arc" :class="{ 'fx-gauge__arc--still': reduced }" cx="50" cy="50" r="45" :stroke-width="thickness" :stroke-dasharray="dash" transform="rotate(-90 50 50)" />
    </svg>
    <div class="fx-gauge__centre" aria-hidden="true"><span><slot :percent="percent">{{ percent }}<small>%</small></slot></span></div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { gaugeDash, percentOf } from './motion.js'
import { useInView, useReducedMotion } from './composables.js'

const props = defineProps({
  value: { type: Number, default: 0 },
  min: { type: Number, default: 0 },
  max: { type: Number, default: 100 },
  /** Accessible name, e.g. "Confidence in the verdict". */
  label: { type: String, required: true },
  /** Read out instead of the number, e.g. "72 percent, fairly sure". */
  text: { type: String, default: '' },
  /** accent, yes, maybe, no or warm. */
  tone: { type: String, default: 'accent' },
  size: { type: Number, default: 112 },
  thickness: { type: Number, default: 9 },
})
const root = ref(null)
const reduced = useReducedMotion()
const seen = useInView(root)
const percent = computed(() => percentOf(props.value, props.min, props.max))
const dash = computed(() => gaugeDash(seen.value || reduced.value ? percent.value : 0).dasharray)
const valueText = computed(() => props.text || `${percent.value} percent`)
</script>

<style scoped>
.fx-gauge { --fx-gauge-color: var(--accent, #70530d); position: relative; display: inline-grid; place-items: center; width: var(--fx-gauge-size); height: var(--fx-gauge-size); flex: none; }
.fx-gauge--yes { --fx-gauge-color: var(--yes, #347556); }
.fx-gauge--maybe { --fx-gauge-color: var(--maybe, #906d1c); }
.fx-gauge--no { --fx-gauge-color: var(--no, #a94f58); }
.fx-gauge--warm { --fx-gauge-color: var(--warm, #a55c32); }
.fx-gauge svg { width: 100%; height: 100%; overflow: visible; }
.fx-gauge__track { fill: none; stroke: color-mix(in srgb, var(--fx-gauge-color) 14%, var(--panel-2, #f4f5fb)); }
.fx-gauge__arc { fill: none; stroke: var(--fx-gauge-color); stroke-linecap: round; transition: stroke-dasharray 1s cubic-bezier(.2, .8, .2, 1); }
.fx-gauge__arc--still { transition: none; }
.fx-gauge__centre { position: absolute; inset: 0; display: grid; place-items: center; font-size: calc(var(--fx-gauge-size) * .22); font-weight: 650; font-variant-numeric: tabular-nums; color: var(--text, #242536); line-height: 1; }
.fx-gauge__centre small { font-size: .55em; font-weight: 600; color: var(--muted, #626579); margin-left: 1px; }
@media (prefers-reduced-motion: reduce) { .fx-gauge__arc { transition: none; } }
</style>
