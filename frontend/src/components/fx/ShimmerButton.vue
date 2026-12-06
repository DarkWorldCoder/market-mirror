<!--
  Ported to Vue from Magic UI's Shimmer Button (https://magicui.design/docs/components/shimmer-button).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: one rotating conic layer behind an inset backdrop (no container queries), colours from the tokens
  (ink button with a gold shimmer, inverted in dark mode), a 44 px target, a visible focus ring, a still border
  under reduced motion. Use it for the one primary action on a screen.
-->
<template>
  <component :is="tag" v-bind="linkAttrs" class="fx-shimmer" :class="{ 'fx-shimmer--still': reduced }" :type="tag === 'button' ? type : undefined" :disabled="tag === 'button' ? disabled : undefined" :style="{ '--fx-shimmer-speed': `${speed}s` }">
    <span class="fx-shimmer__spark" aria-hidden="true"></span>
    <span class="fx-shimmer__backdrop" aria-hidden="true"></span>
    <span class="fx-shimmer__label"><slot /></span>
  </component>
</template>

<script setup>
import { computed, useAttrs } from 'vue'
import { useReducedMotion } from './composables.js'
import { shimmerTag } from './motion.js'

defineOptions({ inheritAttrs: false })
const props = defineProps({
  /** 'button', 'a' or a component such as RouterLink; pass href or to as usual. */
  as: { type: [String, Object], default: 'button' },
  type: { type: String, default: 'button' },
  /** Disabled always renders a real disabled <button>, so a link cannot be followed by click or Enter. */
  disabled: { type: Boolean, default: false },
  /** Seconds per turn of the shimmer. */
  speed: { type: Number, default: 3 },
})
const attrs = useAttrs()
const reduced = useReducedMotion()
const tag = computed(() => shimmerTag(props.as, props.disabled))
// A disabled button must not keep link targets or click handlers that would still fire.
const linkAttrs = computed(() => {
  if (!props.disabled) return attrs
  const { href, to, onClick, target, rel, ...rest } = attrs
  return rest
})
</script>

<style scoped>
.fx-shimmer {
  --fx-shimmer-bg: var(--text, #242536);
  --fx-shimmer-fg: var(--panel, #fff);
  --fx-shimmer-glint: #f4d97c;
  position: relative; isolation: isolate; overflow: hidden; display: inline-flex; align-items: center; justify-content: center;
  min-height: 44px; padding: 0 20px; border-radius: 999px; border: 0; cursor: pointer; white-space: nowrap;
  background: var(--fx-shimmer-bg); color: var(--fx-shimmer-fg); font: inherit; font-size: 14px; font-weight: 600; text-decoration: none;
  box-shadow: 0 1px 2px rgb(0 0 0 / 8%), 0 6px 18px rgb(0 0 0 / 10%);
  transition: transform .15s ease, box-shadow .2s ease;
}
:global([data-theme='dark']) .fx-shimmer { --fx-shimmer-glint: #8a6a14; }
.fx-shimmer:hover { box-shadow: 0 2px 4px rgb(0 0 0 / 10%), 0 10px 24px rgb(0 0 0 / 14%); }
.fx-shimmer:active { transform: translateY(1px); }
.fx-shimmer:focus-visible { outline: 2px solid var(--accent, #70530d); outline-offset: 3px; }
.fx-shimmer:disabled { opacity: .55; cursor: not-allowed; }
.fx-shimmer__spark {
  position: absolute; z-index: -2; left: 50%; top: 50%; width: max(200%, 12rem); aspect-ratio: 1; translate: -50% -50%;
  background: conic-gradient(from 0deg, transparent 0 290deg, var(--fx-shimmer-glint) 340deg, transparent 360deg);
  animation: fx-shimmer-spin var(--fx-shimmer-speed) linear infinite;
}
.fx-shimmer__backdrop { position: absolute; z-index: -1; inset: 1.5px; border-radius: inherit; background: var(--fx-shimmer-bg); box-shadow: inset 0 -8px 10px rgb(255 255 255 / 8%); }
.fx-shimmer__label { display: inline-flex; align-items: center; gap: 8px; }
.fx-shimmer--still .fx-shimmer__spark { animation: none; background: var(--fx-shimmer-glint); opacity: .7; }
@keyframes fx-shimmer-spin { to { rotate: 1turn; } }
@media (prefers-reduced-motion: reduce) { .fx-shimmer__spark { animation: none; } .fx-shimmer { transition: none; } }
</style>
