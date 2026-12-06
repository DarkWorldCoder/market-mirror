<!--
  Ported to Vue from Magic UI's Typing Animation (https://magicui.design/docs/components/typing-animation).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: a timer over pure state (motion.js nextTypingState) instead of motion/react; several phrases type, hold,
  delete and rotate; screen readers get the current whole phrase, not letters; reduced motion shows whole phrases,
  changing every `holdSeconds`; nothing runs while the tab is hidden.
  For a composer placeholder, render it over an empty textarea with pointer-events: none and keep the textarea's own
  placeholder or aria-label for assistive tech.
-->
<template>
  <span class="fx-typing" :class="{ 'fx-typing--cursor': cursor && !reduced }">
    <span class="fx-typing__text" aria-hidden="true">{{ text }}</span>
    <span class="fx-sr-only">{{ current }}</span>
  </span>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { nextTypingState, phrasesKey, typingDelay } from './motion.js'
import { usePageVisible, useReducedMotion } from './composables.js'

const props = defineProps({
  phrases: { type: Array, required: true },
  /** Milliseconds per typed letter (at least 16); deleting runs twice as fast. */
  speed: { type: Number, default: 55 },
  holdSeconds: { type: Number, default: 2.2 },
  cursor: { type: Boolean, default: true },
  loop: { type: Boolean, default: true },
})
const reduced = useReducedMotion()
const visible = usePageVisible()
const fresh = () => ({ index: 0, length: 0, deleting: false, hold: 0, text: '', done: false })
const state = ref(fresh())
const list = computed(() => (props.phrases || []).filter(Boolean).map(String))
const current = computed(() => list.value[state.value.index % Math.max(1, list.value.length)] || '')
const text = computed(() => (reduced.value ? current.value : state.value.text))
let timer = 0

function schedule() {
  clearTimeout(timer)
  if (!visible.value || !list.value.length) return
  if (reduced.value) {
    if (list.value.length < 2 || !props.loop) return
    timer = setTimeout(() => { state.value = { ...fresh(), index: (state.value.index + 1) % list.value.length }; schedule() }, Math.max(0.5, props.holdSeconds) * 1000)
    return
  }
  if (state.value.done) return
  const step = typingDelay(props.speed)
  const next = nextTypingState(list.value, state.value, Math.round((props.holdSeconds * 1000) / step), props.loop)
  state.value = next
  if (next.done) return
  timer = setTimeout(schedule, typingDelay(props.speed, next.deleting))
}
onMounted(schedule)
// Watch the phrases' text, not the array, so an inline array literal in the parent does not restart the typing.
watch(() => phrasesKey(props.phrases), () => { state.value = fresh(); schedule() })
watch([reduced, visible], schedule)
watch(() => props.loop, () => { state.value = { ...state.value, done: false }; schedule() })
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.fx-typing { position: relative; display: inline; }
.fx-typing--cursor .fx-typing__text::after { content: ''; display: inline-block; width: 1.5px; height: 1.05em; margin-left: 2px; vertical-align: -0.15em; background: currentColor; animation: fx-caret 1s steps(1) infinite; }
.fx-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
@keyframes fx-caret { 50% { opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .fx-typing__text::after { animation: none; display: none; } }
</style>
