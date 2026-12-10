<template>
  <!-- [run-index] one chart spec from the run index (bar, stacked bar, grouped bar, line, funnel), with its numbers -->
  <figure v-if="spec" class="ri-chart">
    <figcaption class="ri-chart-title">{{ spec.title }}</figcaption>
    <EChart :option="option" :height="height" :label="ariaLabel" :theme="theme" />
    <details class="ri-numbers">
      <summary>Show the numbers</summary>
      <div class="ri-table-wrap">
        <table>
          <thead><tr><th v-for="h in table.head" :key="h" scope="col">{{ h }}</th></tr></thead>
          <tbody><tr v-for="(r, i) in table.rows" :key="i"><th scope="row">{{ r[0] }}</th><td v-for="(c, j) in r.slice(1)" :key="j">{{ c }}</td></tr></tbody>
        </table>
      </div>
    </details>
  </figure>
</template>
<script setup>
import { computed } from 'vue'
import EChart from '../EChart.vue'
import { palette } from '../../../workspace/charts.js'
import { chartHeight, specOption, specTable, validSpec } from '../../../workspace/runIndex.js'
const props = defineProps({ chart: { type: Object, default: null }, theme: { type: String, default: 'light' } })
const spec = computed(() => validSpec(props.chart))
// the palette reads the theme's CSS variables, so the option is rebuilt when the theme changes
const option = computed(() => { void props.theme; return spec.value ? specOption(props.chart, palette()) : null })
const height = computed(() => chartHeight(props.chart))
const table = computed(() => specTable(props.chart))
const ariaLabel = computed(() => {
  const s = spec.value
  if (!s) return 'Chart'
  const first = table.value.rows.slice(0, 6).map((r) => `${r[0]} ${r.slice(1).join(', ')}`).join('; ')
  return `${s.title}. ${first}${table.value.rows.length > 6 ? '; more in the table below' : ''}`
})
</script>
<style scoped>
.ri-chart { margin: 0; padding: 12px 14px 10px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel); min-width: 0; }
.ri-chart-title { font-size: 13px; font-weight: 600; color: var(--text); margin-bottom: 6px; }
.ri-numbers { margin-top: 4px; font-size: 12px; }
.ri-numbers summary { cursor: pointer; color: var(--muted); padding: 4px 0; min-height: 24px; }
.ri-numbers summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
.ri-table-wrap { overflow-x: auto; }
.ri-numbers table { width: 100%; border-collapse: collapse; margin-top: 4px; }
.ri-numbers th, .ri-numbers td { text-align: left; padding: 4px 8px 4px 0; border-bottom: 1px solid var(--line); font-weight: 400; white-space: nowrap; }
.ri-numbers thead th { color: var(--muted); font-weight: 550; }
</style>
