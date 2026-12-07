<script setup>
import { reactiveOmit } from "@vueuse/core";
import { cn } from "@/components/ui/utils";
import { TabsContent } from "reka-ui";

const props = defineProps({
  value: { type: [String, Number], required: true },
  forceMount: { type: Boolean, required: false },
  asChild: { type: Boolean, required: false },
  as: { type: [String, Object, Function], required: false },
  class: {
    type: [Boolean, null, String, Object, Array],
    required: false,
    skipCheck: true,
  },
});

const delegatedProps = reactiveOmit(props, "class");
</script>

<template>
  <TabsContent
    data-slot="tabs-content"
    :class="cn('focus-ring min-w-0 flex-1', props.class)"
    v-bind="delegatedProps"
  >
    <slot />
  </TabsContent>
</template>
