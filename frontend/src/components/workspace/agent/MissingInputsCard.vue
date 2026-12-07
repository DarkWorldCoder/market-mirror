<template>
  <section ref="rootEl" class="agent-card" :aria-label="card.title || 'A few details'">
    <header><ClipboardList :size="16" aria-hidden="true" /><b>{{ card.title || 'A few details' }}</b><span v-if="answered" class="agent-answered">{{ answered }}</span></header>
    <p v-if="card.reason" class="agent-approval-message">{{ card.reason }}</p>
    <p class="sr-only" role="status" aria-live="polite">{{ announce }}</p>
    <form v-if="!answered" class="agent-form" @submit.prevent="submit">
      <label v-for="f in card.fields" :key="f.name" :class="{ 'agent-filled': filled.has(f.name) }">{{ f.label }}<template v-if="!f.required"> (optional)</template>
        <select v-if="f.type === 'select'" v-model="values[f.name]" :disabled="busy" @change="unmark(f.name)">
          <option value="">Choose…</option>
          <option v-for="o in f.options" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <textarea v-else-if="f.type === 'textarea' || f.type === 'list'" v-model="values[f.name]" rows="3" :disabled="busy" :placeholder="f.type === 'list' ? 'One per line' : ''" @input="unmark(f.name)" />
        <input v-else v-model="values[f.name]" :type="f.type === 'number' ? 'number' : 'text'" :disabled="busy" @input="unmark(f.name)" />
        <small v-if="tried && errors[f.name]">{{ errors[f.name] }}</small>
      </label>
      <div class="agent-actions">
        <button ref="sendEl" type="submit" class="primary" :disabled="busy">Send</button>
        <button type="button" :disabled="busy" @click="emit('answer', { pendingId: card.id, answer: { cancel: true }, label: 'Cancelled' })">Cancel</button>
      </div>
    </form>
  </section>
</template>
<script setup>
import { computed, nextTick, reactive, ref } from 'vue'
import { ClipboardList } from 'lucide-vue-next'
import { formErrors } from '../../../workspace/agentChat.js'
import { fillFields } from '../../../workspace/formFill.js' // [chat-forms]
import { useChatForm } from '../forms/chatForms.js' // [chat-forms]
const props = defineProps({ card: { type: Object, required: true }, answered: { type: String, default: null }, busy: Boolean, latest: Boolean })
const emit = defineEmits(['answer'])
const values = reactive(Object.fromEntries((props.card.fields || []).map((f) => [f.name, ''])))
const tried = ref(false)
const errors = computed(() => formErrors(props.card.fields, values))
function submit() {
  tried.value = true
  if (Object.keys(errors.value).length) return
  emit('answer', { pendingId: props.card.id, answer: { values: { ...values } }, label: 'Sent' })
}
// [chat-forms] typing in the composer fills this card; the person checks the highlighted guesses and presses Send
const filled = ref(new Set()), announce = ref(''), rootEl = ref(null), sendEl = ref(null)
function unmark(name) { if (filled.value.has(name)) { const next = new Set(filled.value); next.delete(name); filled.value = next } }
function fillFromText(text) {
  const { values: next, changed } = fillFields(props.card.fields, text, values)
  if (!changed.length) return false
  Object.assign(values, next)
  filled.value = new Set(changed)
  const missing = Object.keys(errors.value)
  announce.value = missing.length ? `Filled ${changed.length} of ${props.card.fields.length}. Still needed: ${props.card.fields.filter((f) => missing.includes(f.name)).map((f) => f.label).join(', ')}.` : 'Filled. Check the highlighted answers, then press Send.'
  if (missing.length) tried.value = true
  else nextTick(() => sendEl.value?.focus())
  return true
}
// only while its turn is the newest message (or the person is working in the card); a later message releases it
useChatForm({ id: `card-${props.card.id}`, label: 'details', fill: fillFromText },
  { enabled: () => !props.answered && !props.busy, latest: () => props.latest, root: rootEl })
</script>
<style scoped src="./agent-cards.css"></style>
<style scoped>
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
.agent-filled :is(input, textarea, select) { border-color: color-mix(in srgb, var(--accent) 60%, var(--line)); background: color-mix(in srgb, var(--accent) 8%, var(--bg)); }
</style>
