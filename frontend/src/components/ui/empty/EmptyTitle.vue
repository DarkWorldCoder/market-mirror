<script setup>
import { cn } from "@/components/ui/utils";

const props = defineProps({
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});
</script>

<template>
  <div
    data-slot="empty-title"
    :class="cn('text-title font-medium tracking-tight', props.class)"
  >
    <slot />
  </div>
</template>
