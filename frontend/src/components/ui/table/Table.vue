<script setup>
import { ref } from "vue";
import { useResizeObserver } from "@vueuse/core";
import { cn } from "@/components/ui/utils";

const props = defineProps({
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});

// A table wider than its box scrolls sideways; then the box takes focus so keyboard users can scroll it too.
const box = ref(null);
const scrolls = ref(false);
useResizeObserver(box, () => {
  const el = box.value;
  scrolls.value = !!el && el.scrollWidth > el.clientWidth + 1;
});
</script>

<template>
  <div ref="box" data-slot="table-container" class="focus-ring relative w-full overflow-auto" :tabindex="scrolls ? 0 : undefined">
    <table
      data-slot="table"
      :class="cn('w-full caption-bottom text-label', props.class)"
    >
      <slot />
    </table>
  </div>
</template>
