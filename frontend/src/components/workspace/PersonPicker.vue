<template>
  <div class="pp">
    <label :for="inputId" class="pp-label">{{ label }}</label>
    <ComboboxRoot v-model="model" v-model:open="open" ignore-filter :reset-search-term-on-blur="false" :reset-search-term-on-select="false" open-on-click class="pp-root">
      <ComboboxAnchor class="pp-anchor">
        <Search :size="15" class="pp-search" aria-hidden="true" />
        <ComboboxInput :id="inputId" v-model="term" class="pp-input" :display-value="nameOf" placeholder="Search by name, city, country or segment" autocomplete="off" @focus="onFocus" @input="edited = true" />
        <ComboboxTrigger class="pp-trigger" aria-label="Show people"><ChevronDown :size="16" aria-hidden="true" /></ComboboxTrigger>
      </ComboboxAnchor>
      <ComboboxContent class="pp-content" position="popper" :side-offset="4" :avoid-collisions="true" :collision-padding="8">
        <p class="pp-count" role="status">{{ countLine }}</p>
        <ComboboxViewport class="pp-viewport">
          <ComboboxEmpty class="pp-empty">No one matches “{{ query }}”.</ComboboxEmpty>
          <ComboboxGroup v-for="g in found.groups" :key="g.segment" class="pp-group">
            <ComboboxLabel class="pp-group-label"><i :style="{ background: colorOf(g.segment) }" aria-hidden="true"></i>{{ g.segment }}</ComboboxLabel>
            <ComboboxItem v-for="p in g.items" :key="p.agent_id" :value="String(p.agent_id)" class="pp-item" :text-value="p.name || `Person ${p.agent_id}`">
              <span class="pp-name">{{ p.name || `Person ${p.agent_id}` }}</span>
              <span class="pp-where">{{ [p.city, p.country].filter(Boolean).join(', ') || 'No place saved' }}</span>
              <VerdictChip v-if="verdicts[String(p.agent_id)]" class="pp-verdict" :verdict="verdicts[String(p.agent_id)]" />
              <ComboboxItemIndicator class="pp-check"><Check :size="14" aria-hidden="true" /></ComboboxItemIndicator>
            </ComboboxItem>
          </ComboboxGroup>
        </ComboboxViewport>
      </ComboboxContent>
    </ComboboxRoot>
  </div>
</template>

<script setup>
// A searchable person picker for audiences of thousands: type to narrow, at most 50 matches at a time grouped by
// segment, each with their place and simulated answer. Arrow keys, Enter and Escape work (reka-ui Combobox).
import { computed, ref, useId, watch } from 'vue'
import { ComboboxAnchor, ComboboxContent, ComboboxEmpty, ComboboxGroup, ComboboxInput, ComboboxItem, ComboboxItemIndicator, ComboboxLabel, ComboboxRoot, ComboboxTrigger, ComboboxViewport } from 'reka-ui'
import { Check, ChevronDown, Search } from 'lucide-vue-next'
import VerdictChip from './VerdictChip.vue'
import { searchPeople, segmentPalette } from '../../workspace/geoPlace'

const props = defineProps({
  people: { type: Array, default: () => [] },
  // agent id -> yes | maybe | no
  verdicts: { type: Object, default: () => ({}) },
  label: { type: String, default: 'Person' },
  limit: { type: Number, default: 50 }
})
const model = defineModel({ type: String, default: '' })
// edited: the reader has typed since the input last showed the chosen name, so the text is a search
const open = ref(false), term = ref(''), edited = ref(false)
const inputId = `pp-${useId()}`
const byId = computed(() => new Map(props.people.map((p) => [String(p.agent_id), p])))
const nameOf = (id) => { const p = byId.value.get(String(id ?? '')); return p ? p.name || `Person ${p.agent_id}` : '' }
// the input shows the chosen name; until the reader types something else, the list shows everyone
// after a choice (or a selection made elsewhere, such as the map) the input shows that person's name
watch([model, () => props.people.length], () => { term.value = nameOf(model.value); edited.value = false }, { immediate: true })
watch(open, (v) => { if (!v) { term.value = nameOf(model.value); edited.value = false } })
// until the reader types, the input only shows the chosen name and the list shows everyone; once they type, even the
// same name is a search (two people can share it)
const query = computed(() => (edited.value ? term.value.trim() : ''))
const found = computed(() => searchPeople(props.people, query.value, props.limit))
const palette = computed(() => segmentPalette([...new Set(props.people.map((p) => p.segment || 'Unspecified segment'))]))
const colorOf = (seg) => palette.value.colorOf(seg)
const fmt = (n) => Number(n).toLocaleString()
const countLine = computed(() => {
  const { shown, total } = found.value, all = props.people.length
  if (!query.value) return shown < all ? `Showing ${fmt(shown)} of ${fmt(all)} people. Type to narrow.` : `${fmt(all)} ${all === 1 ? 'person' : 'people'}`
  return shown < total ? `Showing ${fmt(shown)} of ${fmt(total)} matches` : `${fmt(total)} ${total === 1 ? 'match' : 'matches'}`
})
function onFocus(e) { e.target?.select?.() }
</script>

<style scoped>
.pp { display: grid; gap: 4px; margin-top: 14px; min-width: 0; max-width: 460px; }
.pp-label { font-size: 12px; font-weight: 600; color: var(--muted); }
.pp-root { min-width: 0; }
.pp-anchor { display: flex; align-items: center; gap: 6px; min-height: 40px; padding: 0 4px 0 10px; border: 1px solid var(--line); border-radius: 10px; background: var(--panel); color: var(--muted); }
.pp-anchor:focus-within { outline: 2px solid var(--accent, #25785d); outline-offset: 1px; }
.pp-input { flex: 1; min-width: 0; border: 0; background: none; color: var(--text); font: inherit; font-size: 13px; outline: none; padding: 8px 0; }
.pp-input::placeholder { color: var(--muted); }
.pp-trigger { display: grid; place-items: center; width: 32px; height: 32px; border: 0; border-radius: 8px; background: none; color: var(--muted); cursor: pointer; }
.pp-trigger:hover { background: var(--panel-2); color: var(--text); }
.pp-trigger:focus-visible { outline: 2px solid var(--accent, #25785d); outline-offset: -2px; }
.pp :deep(.pp-content) { z-index: 50; width: var(--reka-combobox-trigger-width, 100%); min-width: 260px; max-width: calc(100vw - 16px); background: var(--panel); color: var(--text); border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,.18); overflow: hidden; }
.pp :deep(.pp-count) { margin: 0; padding: 8px 12px; font-size: 12px; color: var(--muted); border-bottom: 1px solid var(--line); }
.pp :deep(.pp-viewport) { max-height: min(340px, 50dvh); overflow-y: auto; padding: 4px; }
.pp :deep(.pp-empty) { padding: 12px; font-size: 13px; color: var(--muted); }
.pp :deep(.pp-group-label) { display: flex; align-items: center; gap: 6px; padding: 8px 8px 4px; font-size: 11.5px; font-weight: 600; color: var(--muted); }
.pp :deep(.pp-group-label i) { width: 8px; height: 8px; border-radius: 50%; flex: none; }
.pp :deep(.pp-item) { display: grid; grid-template-columns: minmax(0, 1fr) auto 16px; grid-template-areas: 'name verdict check' 'where verdict check'; align-items: center; gap: 0 8px; min-height: 40px; padding: 5px 8px; border-radius: 8px; cursor: pointer; outline: none; }
.pp :deep(.pp-item[data-highlighted]) { background: var(--panel-2); }
.pp :deep(.pp-item[data-state='checked'] .pp-name) { font-weight: 700; }
.pp :deep(.pp-name) { grid-area: name; font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pp :deep(.pp-where) { grid-area: where; font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pp :deep(.pp-verdict) { grid-area: verdict; }
.pp :deep(.pp-check) { grid-area: check; color: var(--accent, #25785d); }
@media (pointer: coarse) { .pp :deep(.pp-item) { min-height: 44px; } }
</style>
