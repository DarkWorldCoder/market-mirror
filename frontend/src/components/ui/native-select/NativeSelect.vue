<script setup>
import { cn } from "@/components/ui/utils";
import { ChevronDown } from "lucide-vue-next";

// id, aria-label, name and other attributes belong on the <select>, not the wrapper, so <Label for> and
// screen readers find it.
defineOptions({ inheritAttrs: false });
const props = defineProps({ class: { type: null, required: false } });
const model = defineModel({ type: [String, Number], default: "" });
</script>

<template>
  <div data-slot="native-select-wrapper" class="relative inline-flex max-w-full">
    <select
      v-bind="$attrs"
      v-model="model"
      data-slot="native-select"
      :class="cn('focus-ring border-input h-9 w-full min-w-0 appearance-none rounded-md border bg-card py-1 pr-8 pl-3 text-body shadow-xs transition-[color,box-shadow] focus-visible:border-ring disabled:opacity-50', props.class)"
    >
      <slot />
    </select>
    <ChevronDown class="text-muted-foreground pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2" aria-hidden="true" />
  </div>
</template>
