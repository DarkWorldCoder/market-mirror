<template>
  <!-- [run-index] a chat agent answer read from the run index: results, a query, a search, a graph walk or a comparison -->
  <section class="agent-card ri-card" :aria-label="`From the run index: ${card.run}`">
    <ResultsSummary v-if="card.view === 'results'" :name="card.run" :theme="theme" compact />
    <template v-else>
      <RunIndexChart v-for="(c, i) in charts" :key="i" :chart="c" :theme="theme" />
      <ul v-if="hits.length" class="ri-hits" aria-label="What people said">
        <li v-for="(h, i) in hits" :key="i"><blockquote>“{{ h.text }}”</blockquote><cite>{{ [h.name, h.segment, h.country, h.source].filter(Boolean).join(' · ') }}</cite></li>
      </ul>
      <ul v-if="quotes.length" class="ri-hits" aria-label="Quotes">
        <li v-for="(q, i) in quotes" :key="i"><blockquote>“{{ q.text }}”</blockquote><cite>{{ [q.group, q.name, q.segment].filter(Boolean).join(' · ') }}</cite></li>
      </ul>
      <p v-if="summary" class="ri-meta">{{ summary }}<InfoHint v-if="card.note" label="About this answer" :theme="theme">{{ card.note }}</InfoHint></p>
      <p v-else-if="card.note" class="ri-meta">{{ card.note }}</p>
    </template>
  </section>
</template>
<script setup>
import { computed } from 'vue'
import InfoHint from '../InfoHint.vue'
import ResultsSummary from './ResultsSummary.vue'
import RunIndexChart from './RunIndexChart.vue'
import { cardSummary } from '../../../workspace/runIndex.js'
const props = defineProps({ card: { type: Object, required: true }, theme: { type: String, default: 'light' } })
const charts = computed(() => (Array.isArray(props.card.charts) ? props.card.charts.slice(0, 3) : []))
const hits = computed(() => (Array.isArray(props.card.data?.hits) ? props.card.data.hits.slice(0, 6) : []))
const quotes = computed(() => {
  const q = props.card.data?.quotes
  if (!q || typeof q !== 'object') return []
  return Object.entries(q).flatMap(([group, list]) => (Array.isArray(list) ? list.slice(0, 1).map((x) => ({ ...x, group })) : [])).slice(0, 6)
})
const summary = computed(() => cardSummary(props.card))
</script>
<style scoped src="../agent/agent-cards.css"></style>
<style scoped>
.ri-card { display: grid; gap: 12px; }
.ri-hits { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
.ri-hits blockquote { margin: 0; padding-left: 10px; border-left: 2px solid var(--line); font-size: 12.5px; line-height: 1.55; overflow-wrap: anywhere; }
.ri-hits cite { display: block; margin: 2px 0 0 12px; font-style: normal; font-size: 11.5px; color: var(--muted); }
.ri-meta { display: flex; align-items: center; gap: 6px; margin: 0; font-size: 12px; color: var(--muted); }
</style>
