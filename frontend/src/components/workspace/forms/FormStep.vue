<template>
  <section class="fs" :class="{ open, done, invalid: hasErrors && !open }">
    <h3 class="fs-head">
      <button :id="`${uid}-head`" type="button" :aria-expanded="open" :aria-controls="`${uid}-body`" @click="emit('toggle')">
        <span class="fs-num" aria-hidden="true"><Check v-if="done && !open" :size="13" /><template v-else>{{ index }}</template></span>
        <span class="fs-main">
          <span class="fs-title">{{ title }}<span v-if="done && !open" class="sr-only">, done</span></span>
          <span v-if="!open && summary" class="fs-summary">{{ summary }}</span>
          <span v-else-if="!open && !done" class="fs-summary">{{ hasErrors ? 'Needs a few details' : 'Not filled yet' }}</span>
        </span>
        <span v-if="!open && (done || summary)" class="fs-edit" aria-hidden="true">Edit</span>
      </button>
    </h3>
    <div v-if="open" :id="`${uid}-body`" class="fs-body" role="group" :aria-labelledby="`${uid}-head`"><slot /></div>
  </section>
</template>

<script setup>
import { Check } from 'lucide-vue-next'
defineProps({ index: { type: Number, required: true }, title: { type: String, required: true }, summary: { type: String, default: '' },
  open: Boolean, done: Boolean, hasErrors: Boolean })
const emit = defineEmits(['toggle'])
const uid = `fs${Math.random().toString(36).slice(2, 8)}`
</script>

<style scoped>
.fs { border-top: 1px solid var(--line); }
.fs:first-child { border-top: 0; }
.fs-head { margin: 0; font: inherit; }
.fs-head button { display: flex; align-items: center; gap: 12px; width: 100%; padding: 12px 16px; border: 0; background: transparent; color: var(--text); text-align: left; font: inherit; cursor: pointer; min-height: 52px; }
.fs-head button:hover { background: var(--panel-2); }
.fs-head button:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.fs-num { display: grid; place-items: center; flex-shrink: 0; width: 24px; height: 24px; border-radius: 50%; border: 1px solid var(--line); font-size: 12px; font-weight: 700; color: var(--muted); }
.fs.open .fs-num { border-color: var(--accent); color: var(--accent); }
.fs.done .fs-num { background: var(--accent); border-color: var(--accent); color: var(--bg); }
.fs.open.done .fs-num { background: transparent; color: var(--accent); }
.fs-main { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.fs-title { font-weight: 600; font-size: 14px; }
.fs-summary { font-size: 13px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.fs.invalid .fs-summary { color: var(--no, #b42318); }
.fs-edit { font-size: 13px; font-weight: 600; color: var(--accent); flex-shrink: 0; }
.fs-body { padding: 2px 16px 16px 52px; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
@media (max-width: 560px) { .fs-body { padding: 2px 14px 14px; } .fs-head button { padding: 12px 14px; } }
</style>
