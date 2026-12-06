<script setup>
import { reactiveOmit } from "@vueuse/core";
import { cn } from "@/components/ui/utils";
import { Primitive } from "reka-ui";
import { computed } from "vue";
import { useCommand } from ".";

const props = defineProps({
  asChild: { type: Boolean, required: false },
  as: { type: [String, Object, Function], required: false },
  class: { type: null, required: false },
});

const delegatedProps = reactiveOmit(props, "class");

const { filterState } = useCommand();
const isRender = computed(
  () => !!filterState.search && filterState.filtered.count === 0,
);
</script>

<template>
  <Primitive
    v-if="isRender"
    data-slot="command-empty"
    v-bind="delegatedProps"
    :class="cn('py-6 text-center text-body', props.class)"
  >
    <slot />
  </Primitive>
</template>
