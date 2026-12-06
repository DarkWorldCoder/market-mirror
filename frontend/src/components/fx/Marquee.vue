<!--
  Ported to Vue from Magic UI's Marquee (https://magicui.design/docs/components/marquee).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: copies after the first are aria-hidden and inert, so screen readers and the Tab key meet each item once;
  a Pause button (WCAG 2.2.2) and pause on hover or focus; under reduced motion one still row that scrolls sideways
  inside its own box; edges fade with a mask so the page never scrolls sideways.
-->
<template>
  <div class="fx-marquee" :class="{ 'fx-marquee--still': still, 'fx-marquee--vertical': vertical, 'fx-marquee--paused': paused || !visible }" :style="style">
    <div class="fx-marquee__viewport" :role="still ? 'region' : undefined" :aria-label="still ? label : undefined" :tabindex="still ? 0 : undefined">
      <div v-for="n in copies" :key="n" class="fx-marquee__track" :class="{ 'fx-marquee__track--reverse': reverse }" :aria-hidden="n > 1 ? 'true' : undefined" :inert="n > 1 ? true : undefined">
        <slot />
      </div>
    </div>
    <button v-if="!still && pausable" type="button" class="fx-marquee__toggle" :aria-pressed="paused ? 'true' : 'false'" @click="paused = !paused">
      <span aria-hidden="true">{{ paused ? '▶' : '❚❚' }}</span><span class="fx-sr-only">{{ paused ? `Play ${label}` : `Pause ${label}` }}</span>
    </button>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { usePageVisible, useReducedMotion } from './composables.js'

const props = defineProps({
  /** Accessible name of the scrolling group, used for the pause button. */
  label: { type: String, default: 'scrolling items' },
  /** Seconds for one loop. */
  duration: { type: Number, default: 40 },
  gap: { type: String, default: '1rem' },
  repeat: { type: Number, default: 2 },
  reverse: { type: Boolean, default: false },
  vertical: { type: Boolean, default: false },
  pauseOnHover: { type: Boolean, default: true },
  pausable: { type: Boolean, default: true },
})
const reduced = useReducedMotion()
const visible = usePageVisible()
const paused = ref(false)
const still = computed(() => reduced.value)
const copies = computed(() => (still.value ? 1 : Math.max(2, props.repeat)))
const style = computed(() => ({ '--fx-marquee-duration': `${props.duration}s`, '--fx-marquee-gap': props.gap, '--fx-marquee-hover': props.pauseOnHover ? 'paused' : 'running' }))
</script>

<style scoped>
.fx-marquee { position: relative; min-width: 0; max-width: 100%; }
.fx-marquee__viewport {
  display: flex; gap: var(--fx-marquee-gap); overflow: hidden; min-width: 0; padding: 4px 0;
  -webkit-mask-image: linear-gradient(to right, transparent, #000 6%, #000 94%, transparent);
  mask-image: linear-gradient(to right, transparent, #000 6%, #000 94%, transparent);
}
.fx-marquee--vertical .fx-marquee__viewport { flex-direction: column; -webkit-mask-image: linear-gradient(transparent, #000 8%, #000 92%, transparent); mask-image: linear-gradient(transparent, #000 8%, #000 92%, transparent); }
.fx-marquee__track { display: flex; flex-shrink: 0; gap: var(--fx-marquee-gap); justify-content: space-around; animation: fx-marquee-x var(--fx-marquee-duration) linear infinite; }
.fx-marquee--vertical .fx-marquee__track { flex-direction: column; animation-name: fx-marquee-y; }
.fx-marquee__track--reverse { animation-direction: reverse; }
.fx-marquee:hover .fx-marquee__track, .fx-marquee:focus-within .fx-marquee__track { animation-play-state: var(--fx-marquee-hover); }
.fx-marquee--paused .fx-marquee__track { animation-play-state: paused !important; }
.fx-marquee--still .fx-marquee__viewport { overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: thin; -webkit-mask-image: none; mask-image: none; }
.fx-marquee--still .fx-marquee__track { animation: none; }
.fx-marquee__viewport:focus-visible { outline: 2px solid var(--accent, #70530d); outline-offset: 2px; border-radius: 8px; }
.fx-marquee__toggle {
  position: absolute; right: 4px; bottom: 4px; z-index: 2; width: 32px; height: 32px; display: grid; place-items: center;
  border-radius: 999px; border: 1px solid var(--line, #dfe2ef); background: var(--panel, #fff); color: var(--muted, #626579); font-size: 10px; cursor: pointer; opacity: .85;
}
.fx-marquee__toggle:hover, .fx-marquee__toggle:focus-visible { opacity: 1; color: var(--text, #242536); }
.fx-marquee__toggle:focus-visible { outline: 2px solid var(--accent, #70530d); outline-offset: 2px; }
.fx-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
@keyframes fx-marquee-x { from { transform: translateX(0); } to { transform: translateX(calc(-100% - var(--fx-marquee-gap))); } }
@keyframes fx-marquee-y { from { transform: translateY(0); } to { transform: translateY(calc(-100% - var(--fx-marquee-gap))); } }
@media (prefers-reduced-motion: reduce) { .fx-marquee__track { animation: none; } }
</style>
