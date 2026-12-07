// An action from a card in the chat (open a run, compare two runs, open all experiments) while an answer is still
// on its way waits for that answer, then runs. Only the latest waiting action is kept, the chat shows it with a
// Cancel button, and nothing is dropped silently.
import { ref } from 'vue'

/**
 * createIdleQueue({ isBusy }) -> { pending, run(label, fn), flush(), cancel() }
 *   run: does fn() now when the chat is idle, else keeps { label, fn } as the one waiting action. Returns true either
 *        way, so a caller (a link that already called preventDefault, a Compare button that clears its picks) knows
 *        the action will happen.
 *   flush: called when the chat becomes idle; runs the waiting action once.
 */
export function createIdleQueue({ isBusy }) {
  const pending = ref(null)
  function run(label, fn) {
    if (typeof fn !== 'function') return false
    if (!isBusy()) { fn(); return true }
    pending.value = { label: String(label || 'This'), fn }
    return true
  }
  function flush() {
    const next = pending.value
    if (!next || isBusy()) return false
    pending.value = null
    next.fn()
    return true
  }
  function cancel() { pending.value = null }
  return { pending, run, flush, cancel }
}
