// An action from a card in the chat (open a run, compare two runs, open all experiments) while an answer is still
// on its way waits for that answer, then runs. Up to `limit` actions wait in order (the same action twice waits
// once), each tied to the chat it was asked in: switching chats drops them. The chat shows them with Cancel.
import { ref } from 'vue'

/**
 * createIdleQueue({ isBusy, scope?, limit? }) -> { pending, run(label, fn, key?), flush(), cancel() }
 *   run:   does fn() now when the chat is idle; otherwise it waits in order. Returns true either way, so the caller
 *          (a link that cancelled its default, a Compare button that clears its picks) knows the action will happen.
 *          `key` identifies the action (default: the label); a key already waiting is not added twice.
 *   flush: when the chat is idle, runs the waiting actions in order until one makes the chat busy again; actions
 *          asked in another chat (scope() changed) are dropped.
 *   pending: the waiting actions, oldest first ({ label, key, scope, fn }).
 */
export function createIdleQueue({ isBusy, scope = () => '', limit = 3 }) {
  const pending = ref([])
  function run(label, fn, key) {
    if (typeof fn !== 'function') return false
    if (!isBusy()) { fn(); return true }
    const item = { label: String(label || 'This'), key: String(key || label || ''), scope: scope(), fn }
    if (!pending.value.some((p) => p.key === item.key && p.scope === item.scope)) {
      pending.value = [...pending.value, item].slice(-Math.max(1, limit))
    }
    return true
  }
  function flush() {
    let ran = 0
    while (pending.value.length && !isBusy()) {
      const [next, ...rest] = pending.value
      pending.value = rest
      if (next.scope !== scope()) continue        // asked in another chat: never runs here
      next.fn()
      ran++
    }
    return ran > 0
  }
  function cancel() { pending.value = [] }
  return { pending, run, flush, cancel }
}
