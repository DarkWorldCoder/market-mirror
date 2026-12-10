<template>
  <section class="ovi-panel" :aria-labelledby="headingId">
    <div class="ovi-head"><div><h2 :id="headingId" :aria-level="headingLevel === 2 ? undefined : headingLevel"><MessageSquareWarning :size="16" aria-hidden="true" />What stops people across all experiments</h2></div><InfoHint label="How objections are counted">The reasons simulated people gave for not taking the offer, merged across runs. Counts are simulated people; the same people can appear in more than one run.</InfoHint></div>
    <p v-if="!rows.length" class="ovi-empty">No objections recorded yet. They appear once a run includes a buyer survey.</p>
    <template v-else>
      <ol class="ovi-bars" :aria-label="`Top ${rows.length} objections across runs`">
        <li v-for="(row, i) in rows" :key="row.label">
          <div class="ovi-bar-top"><strong :title="row.label">{{ row.label }}</strong><span>{{ row.runs }} {{ plural(row.runs, { one: 'run', other: 'runs' }) }} · {{ number(row.people) }} {{ plural(row.people, { one: 'person', other: 'people' }) }}</span></div>
          <div class="ovi-bar" aria-hidden="true"><span :style="{ width: widths[i] + '%' }"></span></div>
        </li>
      </ol>
    </template>
  </section>
</template>

<script setup>
import { computed, useId } from 'vue'
import { MessageSquareWarning } from 'lucide-vue-next'
import { barWidths } from '../../../workspace/overviewInsights.js'
import { plural } from '../../../workspace/plural.js'
import InfoHint from '../InfoHint.vue'

const props = defineProps({ objections: { type: Array, default: () => [] }, headingLevel: { type: Number, default: 2 } })
// [chat-inline] headingLevel: the level this panel's heading has where it is shown (4 inside a chat card)
const headingId = `ovi-obj-heading-${useId()}`
const rows = computed(() => props.objections.filter((o) => o && o.label).slice(0, 8))
const widths = computed(() => barWidths(rows.value, 'people'))
const number = (v) => new Intl.NumberFormat().format(Number(v) || 0)
</script>
