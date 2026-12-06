<script setup>
import { cn } from "@/components/ui/utils";

const props = defineProps({ class: { type: null, required: false } });
</script>

<template>
  <div data-slot="card-content" :class="cn('px-6', props.class)">
    <slot />
  </div>
</template>
