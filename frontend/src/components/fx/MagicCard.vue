<!--
  Ported to Vue from Magic UI's Magic Card (https://magicui.design/docs/components/magic-card).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: CSS variables instead of motion values, token colours, no effect for touch or keyboard-only use
  (the card looks like a normal card), and nothing moves under reduced motion except the static gradient position.
-->
<template>
  <component :is="as" class="fx-card" :class="{ 'fx-card--lit': lit }" :style="style" @pointermove="move" @pointerleave="leave">
    <span class="fx-card__glow" aria-hidden="true"></span>
    <!-- Edge decorations such as BorderBeam or ShineBorder, positioned against the card itself. -->
    <slot name="decor" />
    <div class="fx-card__body"><slot /></div>
  </component>
</template>

<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  as: { type: String, default: 'div' },
  /** Spotlight radius in px. */
  size: { type: Number, default: 220 },
  color: { type: String, default: 'color-mix(in srgb, var(--accent, #70530d) 14%, transparent)' },
  borderColor: { type: String, default: 'color-mix(in srgb, var(--accent, #70530d) 55%, var(--line, #dfe2ef))' },
})
const x = ref(-999)
const y = ref(-999)
const lit = ref(false)
function move(e) {
  if (e.pointerType === 'touch') return
  const r = e.currentTarget.getBoundingClientRect()
  x.value = e.clientX - r.left
  y.value = e.clientY - r.top
  lit.value = true
}
function leave() { lit.value = false }
const style = computed(() => ({ '--fx-x': `${x.value}px`, '--fx-y': `${y.value}px`, '--fx-size': `${props.size}px`, '--fx-glow': props.color, '--fx-edge': props.borderColor }))
</script>

<style scoped>
.fx-card {
  position: relative; display: block; min-width: 0; border-radius: var(--radius-lg, 12px);
  border: 1px solid var(--line, #dfe2ef); background: var(--panel, #fff); color: var(--text, #242536);
  isolation: isolate; overflow: hidden;
}
.fx-card__glow {
  position: absolute; inset: -1px; z-index: -1; border-radius: inherit; pointer-events: none; opacity: 0;
  background: radial-gradient(var(--fx-size) circle at var(--fx-x) var(--fx-y), var(--fx-glow), transparent 70%);
  transition: opacity .25s ease;
}
.fx-card::after {
  content: ''; position: absolute; inset: 0; border-radius: inherit; pointer-events: none; padding: 1px; opacity: 0;
  background: radial-gradient(calc(var(--fx-size) * .8) circle at var(--fx-x) var(--fx-y), var(--fx-edge), transparent 70%);
  -webkit-mask-image: linear-gradient(#000 0 0), linear-gradient(#000 0 0); -webkit-mask-clip: content-box, border-box; -webkit-mask-composite: xor;
  mask-image: linear-gradient(#000 0 0), linear-gradient(#000 0 0); mask-clip: content-box, border-box; mask-composite: exclude;
  transition: opacity .25s ease;
}
.fx-card--lit .fx-card__glow, .fx-card--lit::after { opacity: 1; }
.fx-card__body { position: relative; min-width: 0; }
@media (prefers-reduced-motion: reduce) { .fx-card__glow, .fx-card::after { transition: none; } }
</style>
