<template>
  <button
    type="button"
    class="autopilot-toggle"
    role="switch"
    :aria-checked="modelValue ? 'true' : 'false'"
    :disabled="disabled"
    :title="modelValue ? 'Autopilot is on: your next message becomes a plan you approve once, then it runs by itself' : 'Turn on Autopilot: plan the whole job, approve it once, and let it run'"
    @click="flip"
  >
    <Plane :size="14" aria-hidden="true" />
    <span>Autopilot</span>
    <span class="autopilot-switch" aria-hidden="true"><span /></span>
  </button>
</template>

<script setup>
import { watch } from 'vue'
import { Plane } from 'lucide-vue-next'
import { autopilotOn, setAutopilot } from '../../workspace/autopilot.js'

// A per-chat switch, off by default. It is remembered for the chat in this browser; a new chat keeps the choice
// made before its first message.
const props = defineProps({ modelValue: Boolean, chatId: { type: String, default: '' }, disabled: Boolean })
const emit = defineEmits(['update:modelValue'])

watch(() => props.chatId, (id, previous) => {
  if (id && !previous) { setAutopilot(id, props.modelValue); return }   // the new chat got its id
  emit('update:modelValue', autopilotOn(id))
}, { immediate: true })

function flip() {
  const next = !props.modelValue
  setAutopilot(props.chatId, next)
  emit('update:modelValue', next)
}
</script>

<style>
.ws .direct-chat .direct-composer-options > button.autopilot-toggle,
.autopilot-toggle {
  display: inline-flex; align-items: center; gap: 6px; height: 30px; min-height: 30px; padding: 6px 8px;
  border: 0; border-radius: 8px; background: transparent; color: var(--muted); font: inherit; font-size: 12px;
  line-height: 18px; cursor: pointer; white-space: nowrap;
}
.autopilot-toggle:hover { background: var(--panel-2); color: var(--text); }
.autopilot-toggle:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.autopilot-toggle:disabled { opacity: .5; cursor: default; }
.autopilot-toggle[aria-checked='true'] { color: var(--accent); }
.autopilot-toggle > svg { width: 14px; height: 14px; flex-shrink: 0; }
.autopilot-switch { position: relative; display: inline-block; width: 24px; height: 14px; border-radius: 999px; background: var(--line); transition: background .15s; }
.autopilot-switch > span { position: absolute; top: 2px; left: 2px; width: 10px; height: 10px; border-radius: 50%; background: var(--panel); box-shadow: 0 1px 2px rgb(0 0 0 / 25%); transition: transform .15s; }
.autopilot-toggle[aria-checked='true'] .autopilot-switch { background: var(--accent); }
.autopilot-toggle[aria-checked='true'] .autopilot-switch > span { transform: translateX(10px); }
@media (max-width: 760px) {
  .ws .direct-chat .direct-composer-options > button.autopilot-toggle { width: 32px; padding: 7px; gap: 0; justify-content: center; }
  .autopilot-toggle > span:not(.autopilot-switch) { display: none; }
  .autopilot-toggle .autopilot-switch { display: none; }
  .autopilot-toggle[aria-checked='true'] { background: color-mix(in srgb, var(--accent) 14%, transparent); }
}
@media (prefers-reduced-motion: reduce) { .autopilot-switch, .autopilot-switch > span { transition: none; } }
</style>
