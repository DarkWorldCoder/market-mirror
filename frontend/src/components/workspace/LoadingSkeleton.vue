<template>
  <div class="ws-skeleton" :class="variant" role="status" aria-live="polite">
    <span class="sr-only">{{ label }}</span>
    <template v-if="variant === 'cards'">
      <div class="ws-skeleton-cards" aria-hidden="true"><ShimmerSkeleton v-for="n in 4" :key="n" height="58px" radius="12px" /></div>
      <ShimmerSkeleton v-for="n in lines" :key="`l${n}`" :width="widths[(n - 1) % widths.length]" height="12px" radius="8px" />
    </template>
    <ShimmerSkeleton v-else-if="variant === 'block'" :height="`${height}px`" radius="12px" />
    <template v-else>
      <ShimmerSkeleton v-for="n in lines" :key="n" :width="widths[(n - 1) % widths.length]" height="12px" radius="8px" />
    </template>
  </div>
</template>
<script setup>
// A quiet placeholder in the shape of what is loading; screen readers hear the label instead.
// The bars are the fx ShimmerSkeleton (a slow sweep, still under reduced motion).
import ShimmerSkeleton from '../fx/ShimmerSkeleton.vue'
defineProps({
  label: { type: String, default: 'Loading' },
  lines: { type: Number, default: 3 },
  variant: { type: String, default: 'lines' },   // lines | cards | block
  height: { type: Number, default: 220 }
})
const widths = ['92%', '78%', '64%', '86%', '52%']
</script>
<style scoped>
.ws-skeleton { display: grid; gap: 10px; padding: 4px 0; min-width: 0; }
.ws-skeleton-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 10px; margin-bottom: 4px; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
</style>
