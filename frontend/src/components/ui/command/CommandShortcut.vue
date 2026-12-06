<script setup>
import { cn } from "@/components/ui/utils";

const props = defineProps({ class: { type: null, required: false } });
</script>

<template>
  <span
    data-slot="command-shortcut"
    :class="
      cn('text-muted-foreground ml-auto text-caption tracking-widest', props.class)
    "
  >
    <slot />
  </span>
</template>
