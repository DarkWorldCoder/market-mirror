<script setup>
// The body of a workspace page, centred with the same side padding everywhere. Two widths:
// wide (1280 px, default) for dashboards, tables and reports; narrow (880 px) for lists, settings and forms.
import { cn } from "@/components/ui/utils";

const props = defineProps({
  width: { type: String, required: false, default: "wide" },
  as: { type: String, required: false, default: "div" },
  class: { type: [Boolean, null, String, Object, Array], required: false, skipCheck: true },
});
</script>

<template>
  <component
    :is="as"
    data-slot="page-container"
    :data-width="width"
    :class="cn('mx-auto w-full min-w-0 px-4 py-6 sm:px-6 lg:px-8', width === 'narrow' ? 'max-w-[880px]' : 'max-w-[1280px]', props.class)"
  >
    <slot />
  </component>
</template>
