<script setup>
import { computed, inject } from "vue";
import { reactiveOmit } from "@vueuse/core";
import { cn } from "@/components/ui/utils";
import { TabsTrigger, useForwardProps } from "reka-ui";

const props = defineProps({
  value: { type: [String, Number], required: true },
  disabled: { type: Boolean, required: false },
  asChild: { type: Boolean, required: false },
  as: { type: [String, Object, Function], required: false },
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});

const delegatedProps = reactiveOmit(props, "class");
const forwardedProps = useForwardProps(delegatedProps);
const variant = inject("tabs-list-variant", computed(() => "pill"));

const variantClass = computed(() => {
  if (variant.value === "vertical") return "min-h-9 justify-start rounded-md px-3 hover:bg-accent/60 data-[state=active]:bg-accent data-[state=active]:text-accent-foreground";
  if (variant.value === "line") return "-mb-px min-h-9 rounded-none border-b-2 border-transparent px-1 pb-2 data-[state=active]:border-primary";
  return "min-h-8 rounded-md border border-transparent px-3 data-[state=active]:border-border data-[state=active]:bg-card data-[state=active]:shadow-xs";
});
</script>

<template>
  <TabsTrigger
    data-slot="tabs-trigger"
    :class="
      cn(
        `focus-ring inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap py-1 text-label font-medium text-muted-foreground transition-[color,background-color,border-color,box-shadow] hover:text-foreground disabled:pointer-events-none disabled:opacity-50 data-[state=active]:text-foreground [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4`,
        variantClass,
        props.class,
      )
    "
    v-bind="forwardedProps"
  >
    <slot />
  </TabsTrigger>
</template>
