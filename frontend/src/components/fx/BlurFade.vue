<!--
  Ported to Vue from Magic UI's Blur Fade (https://magicui.design/docs/components/blur-fade).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: IntersectionObserver and a CSS transition instead of motion/react. Content is in the page from the start
  and keeps its size, so nothing shifts; only opacity, blur and a few pixels of offset change.
  Under reduced motion it is a short opacity fade with no blur or movement.
-->
<template>
  <component :is="as" ref="root" class="fx-fade" :class="{ 'fx-fade--in': shown, 'fx-fade--reduced': reduced }" :style="style"><slot /></component>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { EDGE_SAFE_VIEW, useInView, useReducedMotion } from './composables.js'

const props = defineProps({
  as: { type: String, default: 'div' },
  /** Seconds. */
  delay: { type: Number, default: 0 },
  duration: { type: Number, default: 0.45 },
  offset: { type: Number, default: 8 },
  direction: { type: String, default: 'up' },
  blur: { type: String, default: '6px' },
  /** Animate on mount instead of when scrolled into view. */
  immediate: { type: Boolean, default: false },
})
const root = ref(null)
const reduced = useReducedMotion()
// Zero margin and threshold: a short block at the very end of a page still counts as seen.
const inView = useInView(root, EDGE_SAFE_VIEW)
const mounted = ref(false)
onMounted(() => requestAnimationFrame(() => { mounted.value = true }))
const shown = computed(() => mounted.value && (props.immediate || inView.value))
const style = computed(() => {
  const d = props.offset
  const move = { up: `0 ${d}px`, down: `0 ${-d}px`, left: `${d}px 0`, right: `${-d}px 0` }[props.direction] || `0 ${d}px`
  return { '--fx-fade-delay': `${props.delay}s`, '--fx-fade-duration': `${props.duration}s`, '--fx-fade-move': move, '--fx-fade-blur': props.blur }
})
</script>

<style scoped>
.fx-fade { opacity: 0; translate: var(--fx-fade-move); filter: blur(var(--fx-fade-blur)); transition: opacity var(--fx-fade-duration) ease-out var(--fx-fade-delay), translate var(--fx-fade-duration) ease-out var(--fx-fade-delay), filter var(--fx-fade-duration) ease-out var(--fx-fade-delay); }
.fx-fade--in { opacity: 1; translate: none; filter: none; }
.fx-fade--reduced { translate: none; filter: none; transition: opacity .2s linear; }
@media (prefers-reduced-motion: reduce) { .fx-fade { translate: none; filter: none; transition: opacity .2s linear; } }
@media print { .fx-fade { opacity: 1; translate: none; filter: none; } }
</style>
