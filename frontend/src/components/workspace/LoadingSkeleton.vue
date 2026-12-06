<template>
  <div class="ws-skeleton" :class="variant" role="status" aria-live="polite">
    <span class="sr-only">{{ label }}</span>
    <template v-if="variant === 'cards'">
      <div class="ws-skeleton-cards" aria-hidden="true"><Skeleton v-for="n in 4" :key="n" class="h-14 rounded-lg" /></div>
      <Skeleton v-for="n in lines" :key="`l${n}`" class="h-3" aria-hidden="true" :style="{ width: widths[(n - 1) % widths.length] }" />
    </template>
    <Skeleton v-else-if="variant === 'block'" class="w-full rounded-lg" aria-hidden="true" :style="{ height: `${height}px` }" />
    <template v-else>
      <Skeleton v-for="n in lines" :key="n" class="h-3" aria-hidden="true" :style="{ width: widths[(n - 1) % widths.length] }" />
    </template>
  </div>
</template>
<script setup>
// A quiet placeholder in the shape of what is loading; screen readers hear the label instead.
// The bars are the shared Skeleton; this wrapper adds the status role and the three shapes.
import { Skeleton } from '@/components/ui/skeleton'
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
</style>
