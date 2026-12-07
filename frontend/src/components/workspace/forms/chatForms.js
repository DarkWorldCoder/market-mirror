// While a form in the chat is open, what the person types in the composer fills that form instead of starting a
// new answer. ChatWorkspace provides one registry. A form claims the composer only while it is the newest message
// in the chat or the person is working in it; the newest claim wins. Questions always go to the chat.
import { computed, inject, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { isQuestion } from '../../../workspace/formFill.js'

export const CHAT_FORMS = 'chatForms'

export function createChatForms({ model = ref('') } = {}) {
  const stack = shallowRef([])
  const paused = ref(false)
  // bumped when a message goes to the chat: forms the person was working in let go of the composer
  const generation = ref(0)
  const active = computed(() => (paused.value ? null : stack.value.at(-1) || null))
  const open = computed(() => stack.value.at(-1) || null)
  function claim(handler) {
    stack.value = [...stack.value.filter((h) => h.id !== handler.id), handler]
    return () => { stack.value = stack.value.filter((h) => h !== handler) }
  }
  // true when the open form took the text
  function take(text) {
    const form = active.value
    if (!form || isQuestion(text)) return false
    return form.fill(text) !== false
  }
  function releaseAll() { generation.value++ }
  return { active, open, paused, claim, take, releaseAll, generation, model }
}

/**
 * A form component calls this with its handler, whether it is the newest message (`latest`) and its root element.
 * It claims the composer while it is open for typing and either the newest message or focused by the person
 * (a click or Tab into it); sending a message to the chat ends that, until the person comes back to the form.
 */
export function useChatForm(handler, { enabled, latest, root }) {
  const forms = inject(CHAT_FORMS, null)
  const engaged = ref(false)
  const read = (v) => (typeof v === 'function' ? v() : v?.value)
  let release = null
  const stop = watch(() => read(enabled) && (read(latest) || engaged.value), (on) => {
    release?.(); release = null
    if (on && forms) release = forms.claim(handler)
  }, { immediate: true })
  const stopReset = forms ? watch(forms.generation, () => { engaged.value = false }) : () => {}
  const onFocus = () => { engaged.value = true }
  const stopRoot = watch(() => read(root), (el, old) => {
    old?.removeEventListener('focusin', onFocus)
    el?.addEventListener('focusin', onFocus)
  }, { immediate: true })
  onBeforeUnmount(() => { stop(); stopReset(); stopRoot(); read(root)?.removeEventListener('focusin', onFocus); release?.() })
  return { forms, engaged }
}
