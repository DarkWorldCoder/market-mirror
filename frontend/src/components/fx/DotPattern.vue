<!--
  Ported to Vue from Magic UI's Dot Pattern (https://magicui.design/docs/components/dot-pattern).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: no glow animation (a still background behind content), dot colour from the line token, an optional
  radial fade. Fills its positioned parent, sits behind content, aria-hidden, never takes clicks.
-->
<template>
  <svg class="fx-dots" :class="{ 'fx-dots--fade': fade }" aria-hidden="true" focusable="false">
    <defs>
      <pattern :id="id" :width="gap" :height="gap" patternUnits="userSpaceOnUse">
        <circle :cx="gap / 2" :cy="gap / 2" :r="radius" />
      </pattern>
    </defs>
    <rect width="100%" height="100%" :fill="`url(#${id})`" />
  </svg>
</template>

<script setup>
import { useId } from 'vue'

defineProps({
  gap: { type: Number, default: 16 },
  radius: { type: Number, default: 1 },
  /** 'radial' fades to the edges; false keeps it even. */
  fade: { type: [String, Boolean], default: 'radial' },
})
const id = `fx-dots-${useId()}`
</script>

<style scoped>
.fx-dots { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 0; fill: color-mix(in srgb, var(--muted, #626579) 38%, transparent); }
.fx-dots--fade { -webkit-mask-image: radial-gradient(ellipse at center, #000 30%, transparent 75%); mask-image: radial-gradient(ellipse at center, #000 30%, transparent 75%); }
</style>
