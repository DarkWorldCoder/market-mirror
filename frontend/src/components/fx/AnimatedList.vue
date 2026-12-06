<!--
  Ported to Vue from Magic UI's Animated List (https://magicui.design/docs/components/animated-list).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: Vue TransitionGroup instead of motion/react; the caller owns the items (newest first) instead of a timer
  revealing children one by one, so it shows real events as they arrive. Under reduced motion items appear in place.
  The list is a polite live region only when `live` is set, so screen readers are not flooded by default.
-->
<template>
  <TransitionGroup :tag="tag" :name="reduced ? 'fx-list-still' : 'fx-list'" class="fx-list" :aria-live="live ? 'polite' : undefined" :aria-relevant="live ? 'additions' : undefined">
    <li v-for="row in shown" :key="row.key" class="fx-list__item">
      <slot :item="row.item" :index="row.index">{{ row.item }}</slot>
    </li>
  </TransitionGroup>
</template>

<script setup>
import { computed } from 'vue'
import { useReducedMotion } from './composables.js'
import { listKeys } from './motion.js'

const props = defineProps({
  /** Newest first. Give objects a stable `itemKey` (default `id`); see motion.js listKeys for the fallback. */
  items: { type: Array, default: () => [] },
  itemKey: { type: String, default: 'id' },
  max: { type: Number, default: 0 },
  live: { type: Boolean, default: false },
  tag: { type: String, default: 'ul' },
})
const reduced = useReducedMotion()
// Objects without a key keep the sequence number they first got, for as long as the same object is in the list.
const ids = new WeakMap()
const counter = { n: 0 }
const shown = computed(() => {
  const keys = listKeys(props.items, props.itemKey, ids, counter)
  const rows = props.items.map((item, index) => ({ item, index, key: keys[index] }))
  return props.max > 0 ? rows.slice(0, props.max) : rows
})
</script>

<style scoped>
.fx-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.fx-list__item { min-width: 0; }
.fx-list-enter-active { transition: opacity .35s ease, transform .35s cubic-bezier(.2, .8, .2, 1); }
.fx-list-leave-active { transition: opacity .2s ease; }
.fx-list-move { transition: transform .35s cubic-bezier(.2, .8, .2, 1); }
.fx-list-enter-from { opacity: 0; transform: translateY(-8px) scale(.98); }
.fx-list-leave-to { opacity: 0; }
@media (prefers-reduced-motion: reduce) { .fx-list-enter-active, .fx-list-leave-active, .fx-list-move { transition: none; } }
</style>
