<!--
  Ported to Vue from Magic UI's Ripple (https://magicui.design/docs/components/ripple).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: circles scale with the component (`size`), accent-tinted rings from the tokens, still rings under
  reduced motion. Centre it behind an empty-state icon; aria-hidden and never takes clicks.
-->
<template>
  <span class="fx-ripple" :class="{ 'fx-ripple--still': reduced }" aria-hidden="true">
    <span v-for="i in rings" :key="i" class="fx-ripple__ring" :style="{ width: `${size + (i - 1) * step}px`, height: `${size + (i - 1) * step}px`, opacity: Math.max(0.04, opacity - (i - 1) * 0.04), animationDelay: `${(i - 1) * 0.08}s` }"></span>
  </span>
</template>

<script setup>
import { useReducedMotion } from './composables.js'

defineProps({
  size: { type: Number, default: 72 },
  step: { type: Number, default: 44 },
  rings: { type: Number, default: 5 },
  opacity: { type: Number, default: 0.28 },
})
const reduced = useReducedMotion()
</script>

<style scoped>
.fx-ripple { position: absolute; inset: 0; overflow: hidden; pointer-events: none; z-index: 0; -webkit-mask-image: linear-gradient(#000, transparent 92%); mask-image: linear-gradient(#000, transparent 92%); }
.fx-ripple__ring {
  position: absolute; left: 50%; top: 50%; translate: -50% -50%; border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--accent, #70530d) 55%, transparent);
  background: color-mix(in srgb, var(--accent, #70530d) 10%, transparent);
  animation: fx-ripple 3.4s ease infinite;
}
.fx-ripple--still .fx-ripple__ring { animation: none; }
@keyframes fx-ripple { 0%, 100% { scale: 1; } 50% { scale: .92; } }
@media (prefers-reduced-motion: reduce) { .fx-ripple__ring { animation: none; } }
</style>
