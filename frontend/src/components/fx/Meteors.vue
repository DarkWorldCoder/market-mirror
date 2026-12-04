<!--
  Ported to Vue from Magic UI's Meteors (https://magicui.design/docs/components/meteors).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: seeded positions as a share of the box (same picture on every load, no window width), token colour,
  clipped to its positioned parent, nothing rendered under reduced motion or while the tab is hidden.
  For the sign-in page and empty states only; never behind numbers.
-->
<template>
  <span v-if="!reduced" class="fx-meteors" :class="{ 'fx-meteors--paused': !visible }" aria-hidden="true">
    <span v-for="(m, i) in meteors" :key="i" class="fx-meteor" :style="m"></span>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { seeded } from './motion.js'
import { usePageVisible, useReducedMotion } from './composables.js'

const props = defineProps({
  count: { type: Number, default: 14 },
  angle: { type: Number, default: 215 },
  minDuration: { type: Number, default: 4 },
  maxDuration: { type: Number, default: 10 },
  seed: { type: Number, default: 7 },
})
const reduced = useReducedMotion()
const visible = usePageVisible()
const meteors = computed(() => {
  const rand = seeded(props.seed)
  return Array.from({ length: props.count }, () => ({
    '--fx-angle': `${-props.angle}deg`,
    left: `${Math.round(rand() * 110)}%`,
    animationDelay: `${(rand() * 3).toFixed(2)}s`,
    animationDuration: `${Math.round(props.minDuration + rand() * (props.maxDuration - props.minDuration))}s`,
  }))
})
</script>

<style scoped>
.fx-meteors { position: absolute; inset: 0; overflow: hidden; pointer-events: none; border-radius: inherit; z-index: 0; }
.fx-meteor {
  position: absolute; top: -5%; width: 2px; height: 2px; border-radius: 999px; rotate: var(--fx-angle);
  background: color-mix(in srgb, var(--muted, #626579) 75%, transparent);
  animation: fx-meteor linear infinite;
}
.fx-meteor::before { content: ''; position: absolute; top: 50%; width: 50px; height: 1px; translate: 0 -50%; background: linear-gradient(to right, color-mix(in srgb, var(--muted, #626579) 60%, transparent), transparent); }
.fx-meteors--paused .fx-meteor { animation-play-state: paused; }
@keyframes fx-meteor { 0% { transform: rotate(0) translateX(0); opacity: 1; } 70% { opacity: 1; } 100% { transform: translateX(-500px); opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .fx-meteors { display: none; } }
</style>
