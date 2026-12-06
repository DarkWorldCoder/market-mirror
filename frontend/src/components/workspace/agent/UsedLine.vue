<template>
  <!-- [routing] one quiet line under an agent answer; it opens to show each tool, why it ran and what it cost -->
  <details v-if="summary" class="agent-used">
    <summary>{{ summary }}</summary>
    <ul>
      <li v-for="(u, i) in used" :key="i"><b>{{ u.title }}</b><span>{{ usedDetail(u) }}</span></li>
    </ul>
  </details>
</template>
<script setup>
import { computed } from 'vue'
import { usedDetail, usedSummary } from '../../../workspace/routing.js'
const props = defineProps({ used: { type: Array, default: () => [] } })
const summary = computed(() => usedSummary(props.used))
</script>
<style scoped>
.agent-used { margin: 8px 0 0; font-size: 12px; line-height: 1.6; color: var(--muted); }
.agent-used summary { cursor: pointer; width: fit-content; border-radius: 6px; }
.agent-used summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.agent-used ul { list-style: none; margin: 6px 0 0; padding: 0 0 0 12px; border-left: 1px solid var(--line); }
.agent-used li { display: flex; flex-wrap: wrap; gap: 4px 10px; padding: 2px 0; }
.agent-used b { font-weight: 500; color: var(--text); }
</style>
