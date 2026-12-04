<script setup>
import { reactiveOmit } from "@vueuse/core";
import { cn } from "@/components/ui/utils";
import { DialogTitle, useForwardProps } from "reka-ui";

const props = defineProps({
  asChild: { type: Boolean, required: false },
  as: { type: [String, Object, Function], required: false },
  class: { type: null, required: false },
});

const delegatedProps = reactiveOmit(props, "class");

const forwardedProps = useForwardProps(delegatedProps);
</script>

<template>
  <DialogTitle
    data-slot="dialog-title"
    v-bind="forwardedProps"
    :class="cn('text-title leading-none font-semibold', props.class)"
  >
    <slot />
  </DialogTitle>
</template>
