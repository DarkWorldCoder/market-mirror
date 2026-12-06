<!--
  Ported to Vue from Magic UI's Grid Pattern (https://magicui.design/docs/components/grid-pattern).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: line colour from the tokens, optional highlighted squares in the accent tint, a fade mask by default.
  Fills its positioned parent, sits behind content, aria-hidden, never takes clicks.
-->
<template>
  <svg class="fx-grid" :class="`fx-grid--${fade || 'none'}`" aria-hidden="true" focusable="false">
    <defs>
      <pattern :id="id" :width="size" :height="size" patternUnits="userSpaceOnUse">
        <path :d="`M.5 ${size}V.5H${size}`" fill="none" :stroke-dasharray="dashed ? '3 3' : undefined" />
      </pattern>
    </defs>
    <rect width="100%" height="100%" :fill="`url(#${id})`" stroke="none" />
    <rect v-for="([x, y], i) in squares" :key="i" class="fx-grid__square" :x="x * size + 1" :y="y * size + 1" :width="size - 1" :height="size - 1" />
  </svg>
</template>

<script setup>
import { useId } from 'vue'

defineProps({
  size: { type: Number, default: 32 },
  /** [column, row] cells to tint. */
  squares: { type: Array, default: () => [] },
  dashed: { type: Boolean, default: false },
  /** 'radial', 'top' (fades downward) or false. */
  fade: { type: [String, Boolean], default: 'radial' },
})
const id = `fx-grid-${useId()}`
</script>

<style scoped>
.fx-grid { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 0; stroke: color-mix(in srgb, var(--line, #dfe2ef) 85%, var(--muted, #626579)); }
.fx-grid__square { fill: color-mix(in srgb, var(--accent, #70530d) 9%, transparent); stroke: none; }
.fx-grid--radial { -webkit-mask-image: radial-gradient(ellipse at center, #000 25%, transparent 75%); mask-image: radial-gradient(ellipse at center, #000 25%, transparent 75%); }
.fx-grid--top { -webkit-mask-image: linear-gradient(#000, transparent 85%); mask-image: linear-gradient(#000, transparent 85%); }
</style>
