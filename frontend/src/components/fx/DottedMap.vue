<!--
  Dotted world map, after the idea of Magic UI's Dotted Map (https://magicui.design/docs/components/dotted-map, MIT,
  Copyright (c) Magic UI; see LICENSE-magicui.md in this folder). No code or dependency is shared: the original uses
  the svg-dotted-map package (369 kB unpacked); here the land dots are precomputed from the countries file the app
  already ships (Natural Earth via world-atlas, ISC) into dottedMapData.js (under 3 kB).
  Markers take lon/lat (resolve country names with workspace/audienceGeography.js countryCenter). The map is one
  image for screen readers, with the markers listed as text. Pulses stop under reduced motion.
-->
<template>
  <figure class="fx-map">
    <svg :viewBox="`0 0 ${DOTTED_MAP.cols} ${DOTTED_MAP.rows.length}`" role="img" :aria-label="label" preserveAspectRatio="xMidYMid meet">
      <path class="fx-map__land" :d="landPath" :stroke-width="dotSize" />
      <g v-for="(m, i) in placed" :key="i" class="fx-map__marker" :class="`fx-map__marker--${m.tone || 'accent'}`">
        <circle v-if="!reduced && pulse" class="fx-map__pulse" :cx="m.x" :cy="m.y" :r="m.r" :style="{ animationDelay: `${(i % 6) * 0.4}s` }" />
        <circle class="fx-map__dot" :cx="m.x" :cy="m.y" :r="m.r" />
      </g>
    </svg>
    <figcaption v-if="caption || markers.length" class="fx-map__caption">
      <span v-if="caption">{{ caption }}</span>
      <ul v-if="listMarkers && markers.length" class="fx-sr-only"><li v-for="(m, i) in markers" :key="i">{{ m.label }}<template v-if="m.value !== undefined">: {{ m.value }}</template></li></ul>
    </figcaption>
  </figure>
</template>

<script setup>
import { computed } from 'vue'
import { DOTTED_MAP } from './dottedMapData.js'
import { mapDots, mapPoint } from './motion.js'
import { useReducedMotion } from './composables.js'

const props = defineProps({
  /** [{ lon, lat, label, value?, tone? }] — tone: accent, yes, maybe, no, warm. */
  markers: { type: Array, default: () => [] },
  label: { type: String, default: 'World map' },
  caption: { type: String, default: '' },
  dotSize: { type: Number, default: 0.62 },
  pulse: { type: Boolean, default: true },
  /** Also list the markers as visually hidden text for screen readers. */
  listMarkers: { type: Boolean, default: true },
})
const reduced = useReducedMotion()
const landPath = mapDots(DOTTED_MAP).map(([x, y]) => `M${x + 0.5} ${y + 0.5}h0`).join('')
const placed = computed(() => {
  const vals = props.markers.map(m => Number(m.value) || 0)
  const top = Math.max(1, ...vals)
  return props.markers
    .filter(m => Number.isFinite(m.lon) && Number.isFinite(m.lat))
    .map(m => { const p = mapPoint(m.lon, m.lat, DOTTED_MAP); return { ...m, x: p.x + 0.5, y: p.y + 0.5, r: 0.9 + 1.6 * Math.sqrt((Number(m.value) || top * 0.3) / top) } })
})
</script>

<style scoped>
.fx-map { margin: 0; min-width: 0; }
.fx-map svg { display: block; width: 100%; height: auto; aspect-ratio: 180 / 70; overflow: visible; }
.fx-map__land { fill: none; stroke: color-mix(in srgb, var(--muted, #626579) 42%, transparent); stroke-linecap: round; }
.fx-map__marker { --fx-map-color: var(--accent, #70530d); }
.fx-map__marker--yes { --fx-map-color: var(--yes, #347556); }
.fx-map__marker--maybe { --fx-map-color: var(--maybe, #906d1c); }
.fx-map__marker--no { --fx-map-color: var(--no, #a94f58); }
.fx-map__marker--warm { --fx-map-color: var(--warm, #a55c32); }
.fx-map__dot { fill: var(--fx-map-color); stroke: var(--panel, #fff); stroke-width: .35; }
.fx-map__pulse { fill: var(--fx-map-color); opacity: .35; transform-box: fill-box; transform-origin: center; animation: fx-map-pulse 2.4s ease-out infinite; }
.fx-map__caption { margin-top: 6px; font-size: 12px; color: var(--muted, #626579); }
.fx-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
@keyframes fx-map-pulse { from { transform: scale(1); opacity: .45; } to { transform: scale(3.2); opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .fx-map__pulse { display: none; } }
</style>
