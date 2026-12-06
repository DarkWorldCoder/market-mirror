<script setup>
// The top of every workspace page: optional breadcrumb, the page title (h1 by default), a one-line description and
// the page's actions on the right. Put at most one default (primary) Button in the actions slot.
import { cn } from "@/components/ui/utils";

const props = defineProps({
  title: { type: String, required: false },
  description: { type: String, required: false },
  as: { type: String, required: false, default: "h1" },
  class: { type: [Boolean, null, String, Object, Array], required: false, skipCheck: true },
});
</script>

<template>
  <header data-slot="page-header" :class="cn('mb-6 flex flex-col gap-3', props.class)">
    <div v-if="$slots.breadcrumb" class="min-w-0"><slot name="breadcrumb" /></div>
    <div class="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div class="min-w-0 flex-1 basis-80">
        <component :is="as" data-slot="page-header-title" class="text-page font-semibold tracking-tight text-foreground [overflow-wrap:anywhere] max-sm:text-section">
          <slot name="title">{{ title }}</slot>
        </component>
        <p v-if="description || $slots.description" data-slot="page-header-description" class="mt-1 max-w-prose text-body text-muted-foreground">
          <slot name="description">{{ description }}</slot>
        </p>
      </div>
      <div v-if="$slots.actions" data-slot="page-header-actions" class="flex shrink-0 flex-wrap items-center gap-2">
        <slot name="actions" />
      </div>
    </div>
    <slot />
  </header>
</template>
