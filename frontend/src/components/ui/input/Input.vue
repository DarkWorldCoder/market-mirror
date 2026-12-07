<script setup>
import { cn } from "@/components/ui/utils";

const props = defineProps({ class: { type: null, required: false } });
const model = defineModel({ type: [String, Number], default: "" });
</script>

<template>
  <input
    v-model="model"
    data-slot="input"
    :class="cn('focus-ring placeholder:text-muted-foreground selection:bg-primary selection:text-primary-foreground border-input flex h-9 w-full min-w-0 rounded-md border bg-transparent px-3 py-1 text-lead shadow-xs transition-[color,box-shadow] outline-none disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50 md:text-body focus-visible:border-ring aria-invalid:border-destructive', props.class)"
  />
</template>
