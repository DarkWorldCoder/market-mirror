// The one status line shown while an answer is pending (components/workspace/chat/PendingAnswer.vue). Pure: reads the
// request's live events or the chat agent's turn state and returns plain words.

const ellipsis = (s) => {
  const t = String(s || '').trim().replace(/[.…]+$/, '')
  return t ? `${t}…` : ''
}

/** Live events folded by step (the latest event of a step wins), in arrival order. */
export function activitySteps(events) {
  const out = []
  for (const event of Array.isArray(events) ? events : []) {
    if (!event || typeof event !== 'object') continue
    const key = [event.type, event.id || event.tool || '', event.turn || ''].join(':')
    const i = out.findIndex((x) => x.key === key)
    const item = { ...event, key }
    if (i < 0) out.push(item); else out[i] = item
  }
  return out
}

/**
 * What the pending answer is doing now.
 *   mode   'standard' | 'team' | 'note'
 *   events the request's live events (the plain chat stream)
 *   turn   the chat agent's turn state, when the answer comes from the agent
 *   run    the run the request reads, if any
 */
export function pendingStatus({ mode = 'standard', events = [], turn = null, run = '' } = {}) {
  if (mode === 'note') return 'Sharing your note…'
  if (turn && typeof turn === 'object') {
    const cards = Array.isArray(turn.cards) ? turn.cards : []
    if (turn.pending && cards.some((c) => c.type === 'approval' && !c.answered)) return 'Waiting for approval…'
    const running = [...cards].reverse().find((c) => c.type === 'tool' && c.status === 'running')
    if (running) return ellipsis(running.label || running.tool) || 'Working…'
    if (cards.some((c) => c.type === 'tool' || c.type === 'artifact')) return 'Writing the answer…'
    return run ? 'Reading your runs…' : 'Asking the model…'
  }
  const steps = activitySteps(events)
  const working = steps.filter((s) => s.status === 'working').at(-1)
  if (working) return ellipsis(working.label || working.role || working.tool) || 'Working…'
  if (steps.some((s) => s.status === 'completed')) return mode === 'team' ? 'Bringing the reviews together…' : 'Writing the answer…'
  if (mode === 'team') return 'Asking the reviewers…'
  return run ? 'Reading your runs…' : 'Asking the model…'
}

/** True while a tool card of the turn shows its own progress, so the turn needs no second status line. */
export function toolShowsProgress(turn) {
  return Array.isArray(turn?.cards) && turn.cards.some((c) => c.type === 'tool' && c.status === 'running')
}
