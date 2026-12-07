<template>
  <span v-if="key" class="vchip" :title="title || null">
    <i class="vchip-mark" :class="VERDICT_SHAPES[key]" :style="{ '--vc': VERDICT_COLORS[key] }" aria-hidden="true"></i>{{ VERDICT_LABELS[key] }}
  </span>
</template>

<script setup>
// One answer chip for every audience view: the same colour and shape as the map's dots (VERDICT_COLORS and
// VERDICT_SHAPES) and the same words as the map's key (VERDICT_LABELS). The text stays in the body colour, so it
// reads in light and dark; the colour sits in the mark.
import { computed } from 'vue'
import { VERDICT_COLORS, VERDICT_LABELS, VERDICT_SHAPES, verdictKey } from '../../workspace/geoPlace'

const props = defineProps({ verdict: { type: String, default: '' }, title: { type: String, default: '' }, showNone: Boolean })
const key = computed(() => verdictKey(props.verdict) || (props.showNone ? 'none' : ''))
</script>

<style scoped>
.vchip { display: inline-flex; align-items: center; gap: 6px; padding: 1px 9px 1px 7px; border: 1px solid var(--line); border-radius: 999px; background: var(--panel); color: var(--text); font-size: 12px; font-weight: 600; line-height: 1.6; white-space: nowrap; }
.vchip-mark { width: 10px; height: 10px; border-radius: 50%; flex: none; box-sizing: border-box; background: var(--vc); }
.vchip-mark.half { background: radial-gradient(circle, var(--panel) 0 32%, var(--vc) 34%); }
.vchip-mark.ring { background: var(--panel); border: 2.5px solid var(--vc); }
</style>
