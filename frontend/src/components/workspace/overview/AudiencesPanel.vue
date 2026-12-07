<template>
  <section class="ovi-panel" :aria-labelledby="headingId">
    <div class="ovi-head"><div><h2 :id="headingId" :aria-level="headingLevel === 2 ? undefined : headingLevel"><UsersRound :size="16" aria-hidden="true" />Audiences you keep testing</h2></div><InfoHint label="How audiences are counted">Groups of simulated people that came up in the most runs, with the share who said they would take the offer. Bars show how many runs included the group. Rates are weighted by group size.</InfoHint></div>
    <p v-if="!rows.length" class="ovi-empty">No audience groups recorded yet.</p>
    <template v-else>
      <ol class="ovi-bars" :aria-label="`${rows.length} audience groups, most frequent first`">
        <li v-for="(row, i) in rows" :key="row.segment">
          <div class="ovi-bar-top"><strong :title="row.segment">{{ row.segment }}</strong><span>{{ row.rate == null ? 'No survey rate' : `${pct(row.rate)} said yes` }}</span></div>
          <div class="ovi-bar" aria-hidden="true"><span :style="{ width: widths[i] + '%' }"></span></div>
          <small class="ovi-bar-meta">In {{ row.runs }} {{ plural(row.runs, { one: 'run', other: 'runs' }) }} · {{ number(row.people) }} simulated {{ plural(row.people, { one: 'person', other: 'people' }) }}</small>
        </li>
      </ol>
    </template>
  </section>
</template>

<script setup>
import { computed, useId } from 'vue'
import { UsersRound } from 'lucide-vue-next'
import { barWidths, pct } from '../../../workspace/overviewInsights.js'
import { plural } from '../../../workspace/plural.js'
import InfoHint from '../InfoHint.vue'

const props = defineProps({ segments: { type: Array, default: () => [] }, headingLevel: { type: Number, default: 2 } })
// [chat-inline] headingLevel: the level this panel's heading has where it is shown (4 inside a chat card)
const headingId = `ovi-aud-heading-${useId()}`
const rows = computed(() => props.segments.filter((s) => s && s.segment).slice(0, 8))
const widths = computed(() => barWidths(rows.value, 'runs'))
const number = (v) => new Intl.NumberFormat().format(Number(v) || 0)
</script>
