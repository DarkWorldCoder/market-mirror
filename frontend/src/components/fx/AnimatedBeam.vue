<!--
  Ported to Vue from Magic UI's Animated Beam (https://magicui.design/docs/components/animated-beam).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: a moving stroke dash (CSS) instead of motion-animated gradient coordinates; the path is recomputed with a
  ResizeObserver; colours from the tokens; under reduced motion only the still connecting line is drawn.
  Usage: a positioned container holds the nodes; pass the container and the two node elements (template refs).
  The beam is decorative (aria-hidden); describe the flow in text next to it.
-->
<template>
  <svg v-if="path" class="fx-beam-line" :width="box.width" :height="box.height" :viewBox="`0 0 ${box.width} ${box.height}`" aria-hidden="true" focusable="false">
    <defs>
      <linearGradient :id="gid" gradientUnits="userSpaceOnUse" :x1="reverse ? box.width : 0" y1="0" :x2="reverse ? 0 : box.width" y2="0">
        <stop offset="0" :stop-color="colorFrom" />
        <stop offset="1" :stop-color="colorTo" />
      </linearGradient>
    </defs>
    <path class="fx-beam-line__base" :d="path" :stroke-width="width" />
    <path v-if="!reduced" class="fx-beam-line__light" :class="{ 'fx-beam-line__light--reverse': reverse }" :d="path" :stroke="`url(#${gid})`" :stroke-width="width + 0.5" pathLength="100" :style="{ animationDuration: `${duration}s`, animationDelay: `${delay}s` }" />
  </svg>
</template>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref, useId, watch } from 'vue'
import { beamPath } from './motion.js'
import { useReducedMotion } from './composables.js'

const props = defineProps({
  container: { type: Object, default: null },
  from: { type: Object, default: null },
  to: { type: Object, default: null },
  curvature: { type: Number, default: 0 },
  reverse: { type: Boolean, default: false },
  duration: { type: Number, default: 4 },
  delay: { type: Number, default: 0 },
  width: { type: Number, default: 2 },
  startYOffset: { type: Number, default: 0 },
  endYOffset: { type: Number, default: 0 },
  colorFrom: { type: String, default: 'var(--accent, #70530d)' },
  colorTo: { type: String, default: 'var(--warm, #a55c32)' },
})
const reduced = useReducedMotion()
const gid = `fx-beam-${useId()}`
const path = ref('')
const box = reactive({ width: 0, height: 0 })
let observer = null
const el = (v) => (v && v.$el) || v

function update() {
  const c = el(props.container), a = el(props.from), b = el(props.to)
  if (!c?.getBoundingClientRect || !a?.getBoundingClientRect || !b?.getBoundingClientRect) { path.value = ''; return }
  const r = beamPath(c.getBoundingClientRect(), a.getBoundingClientRect(), b.getBoundingClientRect(), { curvature: props.curvature, startY: props.startYOffset, endY: props.endYOffset })
  box.width = r.width; box.height = r.height; path.value = r.d
}
function observe() {
  observer?.disconnect()
  const c = el(props.container)
  if (c && typeof ResizeObserver !== 'undefined') { observer = new ResizeObserver(update); observer.observe(c); [el(props.from), el(props.to)].forEach(n => n && observer.observe(n)) }
  update()
}
onMounted(observe)
watch(() => [props.container, props.from, props.to, props.curvature, props.startYOffset, props.endYOffset], observe)
onBeforeUnmount(() => observer?.disconnect())
</script>

<style scoped>
.fx-beam-line { position: absolute; inset: 0; pointer-events: none; overflow: visible; z-index: 0; }
.fx-beam-line__base { fill: none; stroke: var(--line, #dfe2ef); stroke-linecap: round; }
.fx-beam-line__light { fill: none; stroke-linecap: round; stroke-dasharray: 18 100; animation: fx-beam-flow 4s linear infinite; }
.fx-beam-line__light--reverse { animation-direction: reverse; }
@keyframes fx-beam-flow { from { stroke-dashoffset: 18; } to { stroke-dashoffset: -100; } }
@media (prefers-reduced-motion: reduce) { .fx-beam-line__light { display: none; } }
</style>
