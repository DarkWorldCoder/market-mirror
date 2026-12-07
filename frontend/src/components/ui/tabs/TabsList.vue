<script setup>
import { computed, provide } from "vue";
import { reactiveOmit } from "@vueuse/core";
import { cn } from "@/components/ui/utils";
import { TabsList, injectTabsRootContext } from "reka-ui";

// variant: "pill" (boxed, default) to switch views inside a card or dialog; "line" (underline) for page-level tabs.
// With orientation="vertical" on Tabs the list stacks and the active item is filled (settings sections).
// Long lists scroll sideways on phones instead of wrapping.
const props = defineProps({
  variant: { type: String, required: false, default: "pill" },
  loop: { type: Boolean, required: false },
  asChild: { type: Boolean, required: false },
  as: { type: [String, Object, Function], required: false },
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});

const delegatedProps = reactiveOmit(props, "class", "variant");
const root = injectTabsRootContext();
const vertical = computed(() => root.orientation.value === "vertical");
provide("tabs-list-variant", computed(() => (vertical.value ? "vertical" : props.variant)));

const variantClass = computed(() => {
  if (vertical.value) return "w-56 max-w-full shrink-0 flex-col items-stretch gap-0.5";
  if (props.variant === "line") return "w-full justify-start gap-4 overflow-x-auto border-b border-border [contain:inline-size] [scrollbar-width:thin]";
  return "min-h-9 max-w-full justify-start overflow-x-auto rounded-lg bg-muted p-0.5 [scrollbar-width:thin]";
});
</script>

<template>
  <TabsList
    data-slot="tabs-list"
    :data-variant="variant"
    v-bind="delegatedProps"
    :class="cn('inline-flex w-fit items-center text-muted-foreground', variantClass, props.class)"
  >
    <slot />
  </TabsList>
</template>
