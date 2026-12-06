<!--
  Own component (MarketMirror, AGPL-3.0). A loading placeholder with a soft light sweep, matching the look of the
  shadcn-vue Skeleton (MIT) in components/ui. It reserves the final size (width, height or lines) so content
  does not jump when it loads. Decorative: wrap a group of them in an element with role="status" and a label
  (LoadingSkeleton.vue already does). Under reduced motion the sweep stops and a still block remains.
-->
<template>
  <span class="fx-skel-group" aria-hidden="true" :style="{ '--fx-skel-radius': radius }">
    <span v-for="i in lines" :key="i" class="fx-skel" :class="{ 'fx-skel--still': reduced }" :style="{ width: lines > 1 && i === lines ? lastWidth : width, height }"></span>
  </span>
</template>

<script setup>
import { useReducedMotion } from './composables.js'

defineProps({
  width: { type: String, default: '100%' },
  height: { type: String, default: '14px' },
  lines: { type: Number, default: 1 },
  lastWidth: { type: String, default: '62%' },
  radius: { type: String, default: '6px' },
})
const reduced = useReducedMotion()
</script>

<style scoped>
.fx-skel-group { display: flex; flex-direction: column; gap: 8px; min-width: 0; width: 100%; }
.fx-skel {
  display: block; max-width: 100%; border-radius: var(--fx-skel-radius);
  background: linear-gradient(100deg, transparent 20%, color-mix(in srgb, var(--panel, #fff) 70%, transparent) 50%, transparent 80%) 0 0 / 200% 100% no-repeat, var(--panel-2, #f4f5fb);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--line, #dfe2ef) 60%, transparent);
  animation: fx-skel-sweep 1.6s ease-in-out infinite;
}
.fx-skel--still { animation: none; background: var(--panel-2, #f4f5fb); }
@keyframes fx-skel-sweep { from { background-position: 150% 0, 0 0; } to { background-position: -50% 0, 0 0; } }
@media (prefers-reduced-motion: reduce) { .fx-skel { animation: none; } }
</style>
