<script setup>
import { cn } from "@/components/ui/utils";

const props = defineProps({ class: { type: null, required: false } });
</script>

<template>
  <p data-slot="card-description" :class="cn('text-muted-foreground text-body', props.class)">
    <slot />
  </p>
</template>
