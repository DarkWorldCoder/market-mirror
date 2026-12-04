// [routing] The chat's routing helpers. The server routes every message (free reads, the run in context, gather ->
// Autopilot, a ranked tool shortlist); these helpers pick the answer mode under Auto, carry the chat's context state
// between turns, shape the pickers' overrides and write the one-line "Used:" summary.

const TEAM = /\b(team review|several (analysts|experts|perspectives|reviewers)|multiple (analysts|experts|perspectives|reviewers)|panel of (experts|analysts)|analysts? (review|debate|panel)|critical review|devil'?s advocate|second opinion|have (the|a) team|ask the team|specialists? review)\b/i

/** Auto mode: Solo for most requests, Team only when the request asks for several analysts. */
export function autoMode(text) {
  return TEAM.test(String(text || '')) ? 'team' : 'standard'
}

/** The answer mode a message uses: an explicit pick wins; Auto decides per message. */
export function modeFor(selected, text) {
  return selected === 'auto' || !selected ? autoMode(text) : selected
}

/** The newest context state the server returned in this conversation (kept on assistant messages). */
export function latestContext(messages) {
  for (const m of [...(messages || [])].reverse()) {
    if (m && m.role === 'assistant' && m.context_state && typeof m.context_state === 'object') return m.context_state
  }
  return null
}

/** Record a plan the browser created from a routed hand-off, so "continue" can reopen it. */
export function withPlan(context, plan) {
  if (!context || !plan?.id) return context
  return { ...context, plan: { id: plan.id, goal: plan.goal || context.plan?.goal || '' } }
}

/** The Tools picker's overrides as the server expects them; empty lists mean Auto. */
export function toolOverrides(value) {
  const pin = Array.isArray(value?.pin) ? [...new Set(value.pin)] : []
  const block = Array.isArray(value?.block) ? [...new Set(value.block)].filter((n) => !pin.includes(n)) : []
  return { pin, block }
}

export function toolChoice(value, name) {
  const v = toolOverrides(value)
  return v.pin.includes(name) ? 'pin' : v.block.includes(name) ? 'block' : 'auto'
}

export function setToolChoice(value, name, choice) {
  const v = toolOverrides(value)
  const pin = v.pin.filter((n) => n !== name)
  const block = v.block.filter((n) => n !== name)
  if (choice === 'pin') pin.push(name)
  if (choice === 'block') block.push(name)
  return { pin, block }
}

export function toolsLabel(value) {
  const v = toolOverrides(value)
  return v.pin.length || v.block.length ? 'Custom' : 'Auto'
}

/** "Used: Results, Objections by country" from the server's used rows. */
export function usedSummary(used) {
  const titles = [...new Set((used || []).map((u) => u?.title).filter(Boolean))]
  return titles.length ? `Used: ${titles.join(', ')}` : ''
}

/** One expanded row: why the tool ran and what it cost. */
export function usedDetail(row) {
  const cost = row?.cost === 'free' ? 'free' : row?.cost || ''
  return [row?.why, cost].filter(Boolean).join(' · ')
}

/** The scope sent with a message: a chosen run, the whole workspace, or Auto (follows the chat). */
export function scopeFor(run, scope) {
  if (run) return 'run'
  return scope === 'workspace' ? 'workspace' : 'auto'
}
