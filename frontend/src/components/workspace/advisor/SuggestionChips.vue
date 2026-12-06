<!--
  [advisor] 2-3 follow-up chips at the end of an agent answer about a run. Each says Free or Asks first. A chip that
  still needs words from the user fills the message box and waits; a complete one sends, and anything that spends
  goes to the chat agent, which shows the approval card first.
-->
<template>
  <div v-if="items.length" class="advice-chips" role="group" aria-label="Suggested next steps">
    <button v-for="c in items" :key="c.id" type="button" :class="['advice-chip', c.cost]" :data-action="c.action" :disabled="busy" :title="chipTitle(c)" @click="emit('chip', c)">
      <span>{{ c.label }}</span><small>{{ c.cost === 'spend' ? 'Asks first' : 'Free' }}</small>
    </button>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { chipTitle, turnChips } from '../../../workspace/advisor.js'
const props = defineProps({ chips: { type: Array, default: () => [] }, busy: Boolean })
const emit = defineEmits(['chip'])
const items = computed(() => turnChips({ chips: props.chips }))
</script>

<style scoped>
.advice-chips { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 4px; }
.advice-chip { display: inline-flex; align-items: center; gap: 8px; max-width: 100%; padding: 6px 12px; min-height: 34px; border: 1px solid var(--line); border-radius: 999px; background: var(--panel); color: var(--text); font: inherit; font-size: 12px; cursor: pointer; text-align: left; }
.advice-chip span { min-width: 0; overflow-wrap: anywhere; }
.advice-chip small { flex-shrink: 0; font-size: 11px; font-weight: 600; padding: 1px 7px; border-radius: 999px; background: var(--panel-2); color: var(--text); }
.advice-chip.spend small { background: color-mix(in srgb, var(--accent) 14%, var(--panel)); }
.advice-chip:hover:not(:disabled) { border-color: color-mix(in srgb, var(--accent) 45%, var(--line)); }
.advice-chip:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.advice-chip:disabled { opacity: .55; cursor: not-allowed; }
@media (pointer: coarse), (max-width: 600px) { .advice-chip { min-height: 44px; } }
</style>
