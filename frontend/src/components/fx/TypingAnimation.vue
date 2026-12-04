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
import { nextTypingState } from './motion.js'
import { usePageVisible, useReducedMotion } from './composables.js'

const props = defineProps({
  phrases: { type: Array, required: true },
  /** Milliseconds per typed letter; deleting runs twice as fast. */
  speed: { type: Number, default: 55 },
  holdSeconds: { type: Number, default: 2.2 },
  cursor: { type: Boolean, default: true },
  loop: { type: Boolean, default: true },
})
const reduced = useReducedMotion()
const visible = usePageVisible()
const state = ref({ index: 0, length: 0, deleting: false, hold: 0, text: '' })
const text = computed(() => (reduced.value ? current.value : state.value.text))
const current = computed(() => props.phrases[state.value.index % Math.max(1, props.phrases.length)] || '')
let timer = 0

function schedule() {
  clearTimeout(timer)
  if (!visible.value || !props.phrases.length) return
  if (reduced.value) {
    if (props.phrases.length < 2 || !props.loop) return
    timer = setTimeout(() => { state.value = { ...state.value, index: (state.value.index + 1) % props.phrases.length }; schedule() }, props.holdSeconds * 1000)
    return
  }
  const holdSteps = Math.round((props.holdSeconds * 1000) / props.speed)
  const next = nextTypingState(props.phrases, state.value, holdSteps)
  const lastPhraseDone = !props.loop && state.value.index === props.phrases.length - 1 && next.hold > 0
  state.value = next
  if (lastPhraseDone) return
  timer = setTimeout(schedule, next.deleting ? props.speed / 2 : props.speed)
}
onMounted(schedule)
watch([reduced, visible, () => props.phrases], schedule)
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.fx-typing { position: relative; display: inline; }
.fx-typing--cursor .fx-typing__text::after { content: ''; display: inline-block; width: 1.5px; height: 1.05em; margin-left: 2px; vertical-align: -0.15em; background: currentColor; animation: fx-caret 1s steps(1) infinite; }
.fx-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
@keyframes fx-caret { 50% { opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .fx-typing__text::after { animation: none; display: none; } }
</style>
