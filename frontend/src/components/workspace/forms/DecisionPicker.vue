<template>
  <div class="dp">
    <div class="dp-search">
      <Search :size="15" aria-hidden="true" />
      <input :id="`${uid}-search`" ref="searchEl" v-model="query" type="search" autocomplete="off" :aria-controls="`${uid}-list`"
        aria-label="Search decisions" placeholder="Search, like price or email" @keydown.down.prevent="focusTile(0)" @keydown.enter.prevent="pickFirst" />
    </div>
    <p v-if="!query" class="dp-label" :id="`${uid}-label`">{{ expanded ? 'All decisions' : 'Top picks' }}</p>
    <p v-else class="dp-label" :id="`${uid}-label`" aria-live="polite">{{ matches.length ? `${matches.length} ${matches.length === 1 ? 'match' : 'matches'}` : 'No match. Try other words, or show all.' }}</p>
    <div :id="`${uid}-list`" ref="listEl" class="dp-list" role="radiogroup" :aria-labelledby="`${uid}-label`" @keydown="onKey">
      <template v-for="section in sections" :key="section.name">
        <p v-if="section.name" class="dp-group" aria-hidden="true">{{ section.name }}</p>
        <button v-for="r in section.recipes" :key="r.id" type="button" role="radio" class="dp-tile" :class="{ on: r.id === modelValue }"
          :aria-checked="r.id === modelValue" :tabindex="r.id === focusId ? 0 : -1" :data-id="r.id" @click="choose(r.id)" @focus="focusId = r.id">
          <span class="dp-symbol" aria-hidden="true">{{ SYMBOLS[r.id] || '◇' }}</span>
          <span class="dp-text"><b>{{ r.name }}</b><small>{{ r.question }}</small></span>
          <span class="dp-check" aria-hidden="true"><Check v-if="r.id === modelValue" :size="15" /></span>
        </button>
      </template>
    </div>
    <div class="dp-foot">
      <button v-if="!query" type="button" class="dp-more" :aria-expanded="expanded" :aria-controls="`${uid}-list`" @click="expanded = !expanded">
        <ChevronDown :size="15" aria-hidden="true" :class="{ flip: expanded }" />{{ expanded ? 'Show top picks' : `Show all ${recipes.length}` }}
      </button>
      <button v-else type="button" class="dp-more" @click="query = ''; expanded = true">Show all {{ recipes.length }}</button>
      <button type="button" class="dp-more" @click="emit('explore')"><Shapes :size="15" aria-hidden="true" />Explore all skills</button>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Check, ChevronDown, Search, Shapes } from 'lucide-vue-next'
import { TOP_PICKS, filterRecipes, groupRecipes } from '../../../workspace/experimentForm.js'

const props = defineProps({ modelValue: { type: String, default: '' }, recipes: { type: Array, required: true } })
const emit = defineEmits(['update:modelValue', 'explore'])
const SYMBOLS = { ads: 'A/B', landing: '▤', saas: '◷', ecommerce: '▱', email: '✉', committee: '◎', concept: '◇', statement: '❝', job: '⚑', appeal: '♡', regional: '文' }
const uid = `dp${Math.random().toString(36).slice(2, 8)}`
const query = ref(''), expanded = ref(false), listEl = ref(null), searchEl = ref(null)
const matches = computed(() => filterRecipes(props.recipes, query.value))
const sections = computed(() => {
  if (query.value) return [{ name: '', recipes: matches.value }]
  if (expanded.value) return groupRecipes(props.recipes)
  // the chosen one stays visible even when it is not a top pick
  const ids = [...TOP_PICKS, ...(props.modelValue && !TOP_PICKS.includes(props.modelValue) ? [props.modelValue] : [])]
  return [{ name: '', recipes: ids.map((id) => props.recipes.find((r) => r.id === id)).filter(Boolean) }]
})
const visible = computed(() => sections.value.flatMap((s) => s.recipes))
const focusId = ref(props.modelValue || TOP_PICKS[0])
watch(visible, (list) => { if (!list.some((r) => r.id === focusId.value)) focusId.value = list.find((r) => r.id === props.modelValue)?.id || list[0]?.id })
watch(() => props.modelValue, (id) => { if (id) focusId.value = id })

function choose(id) { emit('update:modelValue', id); focusId.value = id }
function pickFirst() { if (matches.value[0]) { choose(matches.value[0].id); focusTile(0) } }
async function focusTile(index) {
  await nextTick()
  const tiles = [...(listEl.value?.querySelectorAll('.dp-tile') || [])]
  const tile = tiles[Math.max(0, Math.min(tiles.length - 1, index))]
  if (tile) { focusId.value = tile.dataset.id; tile.focus() }
}
// arrows move between tiles (a radio group); typing a letter goes to the search box
function onKey(event) {
  const tiles = [...listEl.value.querySelectorAll('.dp-tile')]
  const at = tiles.indexOf(document.activeElement)
  if (at < 0) return
  const cols = getComputedStyle(listEl.value).gridTemplateColumns.split(' ').length || 1
  const moves = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols, Home: -at, End: tiles.length - 1 - at }
  if (event.key in moves) {
    event.preventDefault()
    if (event.key === 'ArrowUp' && at - cols < 0) { searchEl.value?.focus(); return }
    focusTile(at + moves[event.key])
  } else if (event.key.length === 1 && /\S/.test(event.key) && !event.ctrlKey && !event.metaKey && !event.altKey) {
    event.preventDefault()
    query.value += event.key
    searchEl.value?.focus()
  }
}
defineExpose({ focus: () => focusTile(Math.max(0, visible.value.findIndex((r) => r.id === focusId.value))) })
</script>

<style scoped>
.dp-search { display: flex; align-items: center; gap: 8px; border: 1px solid var(--line); border-radius: 10px; padding: 0 10px; background: var(--bg); }
.dp-search:focus-within { outline: 2px solid var(--accent); outline-offset: 1px; }
.dp-search svg { color: var(--muted); flex-shrink: 0; }
.dp-search input { flex: 1; min-width: 0; border: 0; background: transparent; color: var(--text); padding: 9px 0; font: inherit; outline: none; }
.dp-label { margin: 12px 0 6px; font-size: 12px; font-weight: 600; color: var(--muted); }
.dp-group { grid-column: 1 / -1; margin: 8px 0 0; font-size: 12px; font-weight: 600; color: var(--muted); }
.dp-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.dp-tile { display: grid; grid-template-columns: 34px 1fr 18px; align-items: center; gap: 10px; text-align: left; padding: 10px 12px; border: 1px solid var(--line); border-radius: 12px; background: var(--panel); color: var(--text); cursor: pointer; font: inherit; min-height: 56px; }
.dp-tile:hover { border-color: color-mix(in srgb, var(--accent) 45%, var(--line)); }
.dp-tile:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.dp-tile.on { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 9%, var(--panel)); box-shadow: inset 0 0 0 1px var(--accent); }
.dp-symbol { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 9px; background: var(--panel-2); font-size: 13px; font-weight: 700; color: var(--accent); }
.dp-tile.on .dp-symbol { background: var(--accent); color: var(--bg); }
.dp-text { display: flex; flex-direction: column; min-width: 0; }
.dp-text b { font-size: 14px; font-weight: 600; }
.dp-text small { font-size: 12.5px; color: var(--muted); line-height: 1.35; }
.dp-check { color: var(--accent); display: grid; place-items: center; }
.dp-foot { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.dp-more { display: inline-flex; align-items: center; gap: 6px; border: 0; background: transparent; color: var(--accent); font: inherit; font-size: 13px; font-weight: 600; padding: 8px 8px; border-radius: 8px; cursor: pointer; min-height: 36px; }
.dp-more:hover { background: var(--panel-2); }
.dp-more:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.dp-more svg { transition: transform .15s ease; }
.dp-more .flip { transform: rotate(180deg); }
@media (max-width: 560px) {
  .dp-list { grid-template-columns: 1fr; }
  .dp-tile { min-height: 48px; padding: 8px 10px; grid-template-columns: 30px 1fr 18px; }
  .dp-text { flex-direction: row; align-items: baseline; gap: 6px; overflow: hidden; }
  .dp-text b { white-space: nowrap; }
  .dp-text small { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .dp-symbol { width: 30px; height: 30px; }
}
@media (prefers-reduced-motion: reduce) { .dp-more svg { transition: none; } }
</style>
