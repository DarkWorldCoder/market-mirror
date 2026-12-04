<!--
  Ported to Vue from Magic UI's Shine Border (https://magicui.design/docs/components/shine-border).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: token colours, the keyframe lives here instead of the Tailwind config, a still border under reduced motion.
  Put it inside a positioned element with a border radius; it never takes clicks.
-->
<template>
  <span class="fx-shine" :class="{ 'fx-shine--still': reduced }" :style="style" aria-hidden="true"></span>
</template>

<script setup>
import { computed } from 'vue'
import { useReducedMotion } from './composables.js'

const props = defineProps({
  borderWidth: { type: Number, default: 1.5 },
  duration: { type: Number, default: 14 },
  /** One colour or a list; defaults to the accent and warm tokens. */
  color: { type: [String, Array], default: () => ['var(--accent, #70530d)', 'var(--warm, #a55c32)', 'var(--accent, #70530d)'] },
})
const reduced = useReducedMotion()
const style = computed(() => ({
  '--fx-shine-width': `${props.borderWidth}px`,
  '--fx-shine-duration': `${props.duration}s`,
  '--fx-shine-colors': Array.isArray(props.color) ? props.color.join(',') : props.color,
  '--fx-shine-still': Array.isArray(props.color) ? props.color[0] : props.color,
}))
</script>

<style scoped>
.fx-shine {
  position: absolute; inset: 0; border-radius: inherit; pointer-events: none;
  padding: var(--fx-shine-width);
  background-image: radial-gradient(transparent, transparent, var(--fx-shine-colors), transparent, transparent);
  background-size: 300% 300%;
  -webkit-mask-image: linear-gradient(#000 0 0), linear-gradient(#000 0 0);
  -webkit-mask-clip: content-box, border-box;
  -webkit-mask-composite: xor;
  mask-image: linear-gradient(#000 0 0), linear-gradient(#000 0 0);
  mask-clip: content-box, border-box;
  mask-composite: exclude;
  animation: fx-shine-move var(--fx-shine-duration) linear infinite;
}
.fx-shine--still { animation: none; background-image: none; background-color: color-mix(in srgb, var(--fx-shine-still) 45%, transparent); }
@keyframes fx-shine-move { 0% { background-position: 0% 0%; } 50% { background-position: 100% 100%; } 100% { background-position: 0% 0%; } }
@media (prefers-reduced-motion: reduce) { .fx-shine { animation: none; } }
</style>
