<script setup>
import { cn } from "@/components/ui/utils";

const props = defineProps({
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
  variant: { type: String, required: false },
});
</script>

<template>
  <legend
    data-slot="field-legend"
    :data-variant="variant"
    :class="
      cn(
        'mb-3 font-medium',
        'data-[variant=legend]:text-lead',
        'data-[variant=label]:text-label',
        props.class,
      )
    "
  >
    <slot />
  </legend>
</template>
