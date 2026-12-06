<!--
  Ported to Vue from Magic UI's Border Beam (https://magicui.design/docs/components/border-beam).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: a CSS keyframe on offset-distance instead of motion/react, colours from the workspace tokens,
  a still accent border under reduced motion, paused while the page is hidden.
  Put it inside a positioned element with a border radius; it covers the border only and never takes clicks.
-->
<template>
  <span class="fx-beam" :class="{ 'fx-beam--still': reduced, 'fx-beam--paused': !visible }" :style="style" aria-hidden="true">
    <span v-if="!reduced" class="fx-beam__light"></span>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { usePageVisible, useReducedMotion } from './composables.js'

const props = defineProps({
  size: { type: Number, default: 64 },
  duration: { type: Number, default: 8 },
  delay: { type: Number, default: 0 },
  borderWidth: { type: Number, default: 1.5 },
  colorFrom: { type: String, default: 'var(--accent, #70530d)' },
  colorTo: { type: String, default: 'var(--warm, #a55c32)' },
  reverse: { type: Boolean, default: false },
})
const reduced = useReducedMotion()
const visible = usePageVisible()
const style = computed(() => ({
  '--fx-beam-size': `${props.size}px`,
  '--fx-beam-duration': `${props.duration}s`,
  '--fx-beam-delay': `${-props.delay}s`,
  '--fx-beam-width': `${props.borderWidth}px`,
  '--fx-beam-from': props.colorFrom,
  '--fx-beam-to': props.colorTo,
  '--fx-beam-direction': props.reverse ? 'reverse' : 'normal',
}))
</script>

<style scoped>
.fx-beam {
  position: absolute; inset: 0; border-radius: inherit; pointer-events: none; overflow: hidden;
  padding: var(--fx-beam-width);
  /* Show only the ring between the content box and the border box. */
  -webkit-mask-image: linear-gradient(#000 0 0), linear-gradient(#000 0 0);
  -webkit-mask-clip: content-box, border-box;
  -webkit-mask-composite: xor;
  mask-image: linear-gradient(#000 0 0), linear-gradient(#000 0 0);
  mask-clip: content-box, border-box;
  mask-composite: exclude;
}
.fx-beam__light {
  position: absolute; width: var(--fx-beam-size); aspect-ratio: 1;
  background: linear-gradient(to left, var(--fx-beam-from), var(--fx-beam-to), transparent);
  offset-path: rect(0 auto auto 0 round var(--fx-beam-size));
  animation: fx-beam-run var(--fx-beam-duration) linear var(--fx-beam-delay) infinite var(--fx-beam-direction);
}
.fx-beam--paused .fx-beam__light { animation-play-state: paused; }
.fx-beam--still { -webkit-mask: none; mask: none; box-shadow: inset 0 0 0 var(--fx-beam-width) color-mix(in srgb, var(--fx-beam-from) 55%, transparent); }
@keyframes fx-beam-run { from { offset-distance: 0%; } to { offset-distance: 100%; } }
@media (prefers-reduced-motion: reduce) { .fx-beam__light { animation: none; display: none; } }
</style>
