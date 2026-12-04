<!--
  Own wrapper (MarketMirror, AGPL-3.0): a key-number tile made of MagicCard (spotlight), NumberTicker and an optional
  BorderBeam, all ported from Magic UI (MIT). For the overview stat row, run key numbers and the spend panel.
  Simulated numbers carry a "Simulated" tag. While `loading`, skeletons hold the final size and the tile is aria-busy.
-->
<template>
  <MagicCard class="fx-stat" :class="{ 'fx-stat--compact': compact }" :aria-busy="loading ? 'true' : undefined">
    <template v-if="highlight && !loading" #decor><BorderBeam :duration="10" /></template>
    <div class="fx-stat__top">
      <component :is="icon" v-if="icon" class="fx-stat__icon" :size="15" aria-hidden="true" />
      <span class="fx-stat__label">{{ label }}</span>
      <span v-if="simulated" class="fx-stat__tag">Simulated</span>
    </div>
    <div class="fx-stat__value">
      <ShimmerSkeleton v-if="loading" width="5.5ch" height="1em" />
      <template v-else-if="value === null || value === undefined">
        <span class="fx-stat__none">{{ emptyText }}</span>
      </template>
      <NumberTicker v-else :value="value" :format="format" :decimals="decimals" :currency="currency" :prefix="prefix" :suffix="suffix" />
    </div>
    <div v-if="loading || caption || delta !== null" class="fx-stat__bottom">
      <ShimmerSkeleton v-if="loading" width="70%" height="11px" />
      <template v-else>
        <span v-if="delta !== null && delta !== undefined" class="fx-stat__delta" :class="`fx-stat__delta--${deltaTone}`">
          <span aria-hidden="true">{{ delta > 0 ? '▲' : delta < 0 ? '▼' : '■' }}</span>
          <span>{{ deltaText }}</span>
          <span class="fx-sr-only">{{ deltaSpoken }}</span>
        </span>
        <span v-if="caption" class="fx-stat__caption">{{ caption }}</span>
      </template>
    </div>
  </MagicCard>
</template>

<script setup>
import { computed } from 'vue'
import MagicCard from './MagicCard.vue'
import NumberTicker from './NumberTicker.vue'
import BorderBeam from './BorderBeam.vue'
import ShimmerSkeleton from './ShimmerSkeleton.vue'
import { formatTicker } from './motion.js'

const props = defineProps({
  label: { type: String, required: true },
  value: { type: Number, default: null },
  format: { type: String, default: 'decimal' },
  decimals: { type: Number, default: 0 },
  currency: { type: String, default: 'USD' },
  prefix: { type: String, default: '' },
  suffix: { type: String, default: '' },
  caption: { type: String, default: '' },
  /** Change against a reference, in the value's own units (points for a percent). */
  delta: { type: Number, default: null },
  deltaUnit: { type: String, default: '' },
  /** Which direction is good: 'up', 'down' or 'none' (neutral colouring). */
  goodWhen: { type: String, default: 'up' },
  deltaReference: { type: String, default: 'the previous run' },
  icon: { type: [Object, Function], default: null },
  simulated: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  highlight: { type: Boolean, default: false },
  compact: { type: Boolean, default: false },
  emptyText: { type: String, default: 'Not recorded' },
})
const deltaTone = computed(() => {
  if (!props.delta || props.goodWhen === 'none') return 'flat'
  return (props.delta > 0) === (props.goodWhen === 'up') ? 'good' : 'bad'
})
const deltaText = computed(() => `${formatTicker(Math.abs(props.delta), { decimals: props.decimals })}${props.deltaUnit ? ` ${props.deltaUnit}` : ''}`)
const deltaSpoken = computed(() => `${props.delta > 0 ? 'Up' : props.delta < 0 ? 'Down' : 'No change,'} ${props.delta ? deltaText.value : ''} from ${props.deltaReference}`.replace(/\s+/g, ' '))
</script>

<style scoped>
.fx-stat { padding: 14px 16px; display: flex; flex-direction: column; gap: 6px; }
.fx-stat :deep(.fx-card__body) { display: flex; flex-direction: column; gap: 6px; }
.fx-stat__top { display: flex; align-items: center; gap: 6px; min-width: 0; font-size: 12px; color: var(--muted, #626579); }
.fx-stat__icon { flex: none; color: var(--accent, #70530d); }
.fx-stat__label { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
.fx-stat__tag { margin-left: auto; flex: none; font-size: 11px; line-height: 18px; padding: 0 7px; border-radius: 999px; background: var(--panel-2, #f4f5fb); border: 1px solid var(--line, #dfe2ef); color: var(--muted, #626579); }
.fx-stat__value { font-size: 28px; line-height: 1.15; font-weight: 650; letter-spacing: -.02em; color: var(--text, #242536); min-height: 1.15em; display: flex; align-items: center; }
.fx-stat--compact .fx-stat__value { font-size: 22px; }
.fx-stat__none { font-size: 15px; font-weight: 500; color: var(--muted, #626579); letter-spacing: 0; }
.fx-stat__bottom { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; min-height: 18px; font-size: 12px; color: var(--muted, #626579); }
.fx-stat__delta { display: inline-flex; align-items: center; gap: 3px; font-weight: 600; font-variant-numeric: tabular-nums; padding: 0 6px; border-radius: 999px; line-height: 20px; }
.fx-stat__delta > span:first-child { font-size: 9px; }
.fx-stat__delta--good { color: color-mix(in srgb, var(--yes, #347556) 80%, var(--text, #242536)); background: color-mix(in srgb, var(--yes, #347556) 11%, transparent); }
.fx-stat__delta--bad { color: color-mix(in srgb, var(--no, #a94f58) 80%, var(--text, #242536)); background: color-mix(in srgb, var(--no, #a94f58) 11%, transparent); }
.fx-stat__delta--flat { color: var(--muted, #626579); background: var(--panel-2, #f4f5fb); }
.fx-stat__caption { min-width: 0; }
.fx-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
</style>
