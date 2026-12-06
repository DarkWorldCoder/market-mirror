<!--
  Ported to Vue from Magic UI's Number Ticker (https://magicui.design/docs/components/number-ticker).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: requestAnimationFrame instead of motion/react, Intl formatting with fixed decimals, the final value
  reserves the width so nothing shifts, screen readers get the final value only, reduced motion shows it at once.
-->
<template>
  <span ref="root" class="fx-ticker" :class="{ 'fx-ticker--live': animating }">
    <span class="fx-ticker__ghost" aria-hidden="true">{{ finalText }}</span>
    <span class="fx-ticker__value" aria-hidden="true">{{ shownText }}</span>
    <span class="fx-sr-only">{{ finalText }}</span>
  </span>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { formatTicker, tickerValue } from './motion.js'
import { useInView, useReducedMotion } from './composables.js'

const props = defineProps({
  value: { type: Number, default: 0 },
  /** Number to count from on first view; later changes count from the previous value. */
  startValue: { type: Number, default: 0 },
  /** 'decimal', 'percent' (42 means 42 %), 'currency' or 'compact'. */
  format: { type: String, default: 'decimal' },
  decimals: { type: Number, default: 0 },
  currency: { type: String, default: 'USD' },
  prefix: { type: String, default: '' },
  suffix: { type: String, default: '' },
  duration: { type: Number, default: 1200 },
  delay: { type: Number, default: 0 },
})

const reduced = useReducedMotion()
const root = ref(null)
const inView = useInView(root)
const current = ref(props.startValue)
const animating = ref(false)
let frame = 0
let timer = 0

const opts = computed(() => ({ decimals: props.decimals, style: props.format, currency: props.currency, prefix: props.prefix, suffix: props.suffix }))
const finalText = computed(() => formatTicker(props.value, opts.value))
const shownText = computed(() => formatTicker(current.value, opts.value))

function stop() { cancelAnimationFrame(frame); clearTimeout(timer); animating.value = false }

function run(from, to) {
  stop()
  if (reduced.value || from === to || !(props.duration > 0)) { current.value = to; return }
  timer = setTimeout(() => {
    const start = performance.now()
    animating.value = true
    const tick = (now) => {
      current.value = tickerValue(from, to, now - start, props.duration)
      if (now - start < props.duration) frame = requestAnimationFrame(tick)
      else { current.value = to; animating.value = false }
    }
    frame = requestAnimationFrame(tick)
  }, props.delay)
}

onMounted(() => {
  // Before it is seen the tile shows the real value, so a screenshot or a slow observer never shows a wrong number.
  current.value = props.value
  watch(inView, seen => { if (seen) run(reduced.value ? props.value : props.startValue, props.value) }, { immediate: true })
})
// Before the first view the shown number must still follow the value (print, PDF, a tile that is never scrolled to).
watch(() => props.value, (to, from) => { if (inView.value) run(Number.isFinite(from) ? current.value : props.startValue, to); else current.value = to })
watch(reduced, r => { if (r) { stop(); current.value = props.value } })
onBeforeUnmount(stop)
defineExpose({ el: root })
</script>

<style scoped>
.fx-ticker { display: inline-grid; font-variant-numeric: tabular-nums; white-space: nowrap; }
.fx-ticker > span { grid-area: 1 / 1; }
.fx-ticker__ghost { visibility: hidden; }
.fx-ticker__value { text-align: inherit; }
.fx-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
</style>
