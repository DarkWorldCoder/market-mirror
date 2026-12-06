<template>
  <section class="ovi-panel" aria-labelledby="ovi-spend-heading">
    <div class="ovi-head"><div><h2 id="ovi-spend-heading"><Wallet :size="16" aria-hidden="true" />Model spend</h2></div><InfoHint label="How spend is estimated">What the AI model calls probably cost, from the spending cap each run recorded. An estimate at list prices, not a bill. Only runs started with a spending cap record one.</InfoHint></div>
    <p v-if="!rows.length" class="ovi-empty">No spend recorded yet.</p>
    <template v-else>
      <div class="ovi-spend-top">
        <StatTile class="ovi-spend-tile" label="Estimated spend" :icon="Wallet" :value="total" format="currency" :decimals="Math.abs(total ?? 0) < 10 ? 2 : 0" :caption="`Across ${rows.length} ${plural(rows.length, { one: 'run', other: 'runs' })}`" compact empty-text="Not recorded" />
        <figure v-if="caps" class="ovi-spend-gauge">
          <CircularGauge :value="Math.min(caps.percent, 100)" :size="88" :thickness="10" :tone="caps.percent >= 100 ? 'no' : caps.percent >= 80 ? 'maybe' : 'accent'" label="Spend against the spending caps" :text="`${usd(caps.spent)} of ${usd(caps.cap)} in caps, ${caps.percent} percent`">{{ caps.percent }}<small>%</small></CircularGauge>
          <figcaption>{{ usd(caps.spent) }} of {{ usd(caps.cap) }} in caps<template v-if="caps.runs < rows.length"> ({{ caps.runs }} capped {{ plural(caps.runs, { one: 'run', other: 'runs' }) }})</template></figcaption>
        </figure>
      </div>
      <ol class="ovi-bars" aria-label="Estimated spend per run, highest first">
        <li v-for="(row, i) in rows.slice(0, 8)" :key="row.run">
          <div class="ovi-bar-top"><RouterLink :to="runLink(row.run)" :title="row.title || row.run">{{ row.title || row.run }}</RouterLink><span>{{ usd(row.spent_usd) }}<template v-if="row.limit_usd"> of {{ usd(row.limit_usd) }} cap</template><b v-if="row.reached" class="ovi-tag warn">Cap reached</b></span></div>
          <div class="ovi-bar" aria-hidden="true"><span :style="{ width: widths[i] + '%' }"></span></div>
        </li>
      </ol>
    </template>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { Wallet } from 'lucide-vue-next'
import { barWidths, capUse, usd } from '../../../workspace/overviewInsights.js'
import { CircularGauge, StatTile } from '../../fx'
import { plural } from '../../../workspace/plural.js'
import { runLink } from '../../../router/links.js'
import InfoHint from '../InfoHint.vue'

const props = defineProps({ spend: { type: Object, required: true } })
const rows = computed(() => props.spend.runs.filter((r) => r && typeof r.spent_usd === 'number'))
const widths = computed(() => barWidths(rows.value.slice(0, 8), 'spent_usd'))
const total = computed(() => (typeof props.spend.total_usd === 'number' && Number.isFinite(props.spend.total_usd) ? props.spend.total_usd : null))
const caps = computed(() => capUse(rows.value))
</script>

<style scoped>
.ovi-tag.warn { color: color-mix(in srgb, var(--maybe) 55%, var(--text)); }
.ovi-spend-top { display: flex; align-items: stretch; gap: 12px; flex-wrap: wrap; }
.ovi-spend-tile { flex: 1 1 180px; }
.ovi-spend-gauge { margin: 0; display: flex; align-items: center; gap: 10px; flex: 0 1 auto; min-width: 0; }
.ovi-spend-gauge figcaption { font-size: 12px; line-height: 1.5; color: var(--muted); max-width: 16ch; }
</style>
