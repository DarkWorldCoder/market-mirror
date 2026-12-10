<template>
  <section class="ovi-panel" :aria-labelledby="headingId">
    <div class="ovi-head"><div><h2 :id="headingId" :aria-level="headingLevel === 2 ? undefined : headingLevel"><Target :size="16" aria-hidden="true" />Buying intent across runs</h2></div><InfoHint label="How buying intent is shown">Share of simulated people who said they would take the offer. The bar shows the likely range for that many people. Hollow dots mark runs with fewer than 30 people, where the range is wide.</InfoHint></div>
    <p v-if="!data.rows.length" class="ovi-empty">No run has a buyer survey yet, so there is no buying intent to compare.</p>
    <template v-else>
      <ul :id="listId" class="ovi-intent-list" :aria-label="`Simulated buying intent for ${data.total} runs, newest first`">
        <li v-for="row in data.rows" :key="row.run">
          <ChatRunLink class="ovi-intent-row" :run="row.run" :aria-label="`${row.title || row.run}: ${pct(row.rate)} said yes out of ${row.n} simulated people, likely range ${pct(row.low)} to ${pct(row.high)}${row.small ? ', small sample' : ''}. Open run.`">
            <span class="ovi-intent-name"><strong :title="row.title || row.run">{{ row.title || row.run }}</strong><small>{{ row.date || 'No date' }} · {{ row.n }} people<span v-if="row.small" class="ovi-tag warn">Small sample</span></small></span>
            <span class="ovi-track" aria-hidden="true"><span class="ovi-range" :style="{ left: position(row.low, data.axis) + '%', width: Math.max(0.8, position(row.high, data.axis) - position(row.low, data.axis)) + '%' }"></span><span class="ovi-dot" :class="{ hollow: row.small }" :style="{ left: position(row.rate, data.axis) + '%' }"></span></span>
            <span class="ovi-intent-value"><strong>{{ pct(row.rate) }}</strong><small>{{ pct(row.low) }}–{{ pct(row.high) }}</small></span>
          </ChatRunLink>
        </li>
      </ul>
      <div class="ovi-axis" aria-hidden="true"><span>0%</span><span>{{ data.axis }}%</span></div>
      <Button v-if="data.total > limit" type="button" variant="link" size="sm" class="intent-more" :aria-expanded="all" :aria-controls="listId" @click="all = !all">{{ all ? 'Show fewer' : `Show all ${data.total} runs` }}</Button>
    </template>
  </section>
</template>

<script setup>
import ChatRunLink from '../chat/ChatRunLink.vue'
import { computed, ref, useId } from 'vue'
import { Target } from 'lucide-vue-next'
import { Button } from '../../ui/button'
import { intentRows, pct, position } from '../../../workspace/overviewInsights.js'
import InfoHint from '../InfoHint.vue'

const props = defineProps({ intent: { type: Array, default: () => [] }, headingLevel: { type: Number, default: 2 } })
// [chat-inline] headingLevel: the level this panel's heading has where it is shown (4 inside a chat card)
const headingId = `ovi-intent-heading-${useId()}`
const limit = 8
const all = ref(false)
const listId = `ovi-intent-${useId()}`
const data = computed(() => intentRows(props.intent, all.value ? Infinity : limit))
</script>

<style scoped>
/* [chat-inline] in the chat a run link is a button (ChatRunLink): the same look as the page's link */
.chat-run-link.ovi-intent-row { width: calc(100% + 16px); text-align: left; }
.ovi-tag.warn { color: color-mix(in srgb, var(--maybe) 55%, var(--text)); }
.intent-more { align-self: flex-start; padding-inline: 0; }
</style>
