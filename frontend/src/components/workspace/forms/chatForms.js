// While a form in the chat is open, what the person types in the composer fills that form instead of starting a
// new answer. ChatWorkspace provides one registry; each open form claims it, the newest claim wins.
import { computed, inject, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { extractFields, hasAny, isQuestion } from '../../../workspace/formFill.js'

export const CHAT_FORMS = 'chatForms'

export function createChatForms() {
  const stack = shallowRef([])
  const paused = ref(false)
  const active = computed(() => (paused.value ? null : stack.value.at(-1) || null))
  const open = computed(() => stack.value.at(-1) || null)
  function claim(handler) {
    stack.value = [...stack.value.filter((h) => h.id !== handler.id), handler]
    return () => { stack.value = stack.value.filter((h) => h !== handler) }
  }
  // true when the open form took the text; a plain question with nothing to place still goes to the chat
  function take(text) {
    const form = active.value
    if (!form) return false
    if (isQuestion(text) && !hasAny(extractFields(text))) return false
    return form.fill(text) !== false
  }
  return { active, open, paused, claim, take }
}

// A form component calls this with its handler and a ref/getter that says whether it is open for typing.
export function useChatForm(handler, enabled) {
  const forms = inject(CHAT_FORMS, null)
  let release = null
  const stop = watch(() => (typeof enabled === 'function' ? enabled() : enabled?.value), (on) => {
    release?.(); release = null
    if (on && forms) release = forms.claim(handler)
  }, { immediate: true })
  onBeforeUnmount(() => { stop(); release?.() })
  return forms
}
