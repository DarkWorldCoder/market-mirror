// Autopilot in the chat: the API client for /api/workspace/autopilot/plans and the pure helpers its cards use.
// The server decides what runs: the plan's steps, their cost class, the cap and every pause. These helpers only
// shape what it sent for display and check what the user typed before it goes back.
import { api } from './api.js'

export const PLANS = '/api/workspace/autopilot/plans'
export const OPEN = ['needs_input', 'awaiting_approval', 'running', 'paused']
export const ENDED = ['stopped', 'done', 'failed']
export const MAX_CAP = 1000

const path = (id, action = '') => `${PLANS}/${encodeURIComponent(id)}${action ? `/${action}` : ''}`

// ---- client --------------------------------------------------------------------------------------------------

export function createPlan({ sessionId, goal, model, run, budget }, request = api) {
  return request(PLANS, { method: 'POST', body: { session_id: sessionId, goal, ...(model ? { model } : {}), ...(run ? { run } : {}), ...(budget ? { budget_usd: Number(budget) } : {}) } }) // [routing] budget
}
export function getPlan(id, since, request = api) {
  return request(path(id) + (since != null ? `?since=${encodeURIComponent(since)}` : ''))
}
export function listPlans(sessionId, request = api) {
  return request(`${PLANS}?session_id=${encodeURIComponent(sessionId)}`).then((d) => d?.plans || [])
}
export function submitInputs(id, values, request = api) {
  return request(path(id, 'inputs'), { method: 'POST', body: { values } })
}
export function approvePlan(id, { revision, capUsd, allowOutside }, request = api) {
  return request(path(id, 'approve'), { method: 'POST', body: { revision, cap_usd: Number(capUsd), allow_outside: !!allowOutside } })
}
export function pausePlan(id, request = api) {
  return request(path(id, 'pause'), { method: 'POST', body: {} })
}
export function resumePlan(id, { decision = 'resume', capUsd } = {}, request = api) {
  return request(path(id, 'resume'), { method: 'POST', body: { decision, ...(capUsd != null && capUsd !== '' ? { cap_usd: Number(capUsd) } : {}) } })
}
export function stopPlan(id, request = api) {
  return request(path(id, 'stop'), { method: 'POST', body: {} })
}
export function liftCap(id, request = api) {
  return request(path(id, 'lift-cap'), { method: 'POST', body: {} })
}
export function changePlan(id, { revision, steps }, request = api) {
  return request(path(id, 'change'), { method: 'POST', body: { revision, steps } })
}

/** The plan after a poll: an unchanged reply ({changed: false}) keeps the plan already shown. */
export function mergePoll(current, reply) {
  if (!reply || reply.changed === false) return current
  return reply
}

// ---- per-chat toggle -----------------------------------------------------------------------------------------

const KEY = 'mm-autopilot'
function readAll(storage) {
  try { const v = JSON.parse(storage?.getItem(KEY) || '{}'); return v && typeof v === 'object' && !Array.isArray(v) ? v : {} } catch { return {} }
}
/** Autopilot is off unless it was turned on for this chat. */
export function autopilotOn(chatId, storage = globalThis.localStorage) {
  return !!(chatId && readAll(storage)[chatId])
}
export function setAutopilot(chatId, on, storage = globalThis.localStorage) {
  if (!chatId) return
  try {
    const all = readAll(storage)
    if (on) all[chatId] = true
    else delete all[chatId]
    const ids = Object.keys(all)
    for (const id of ids.slice(0, Math.max(0, ids.length - 200))) delete all[id]    // keep the newest 200 chats
    storage?.setItem(KEY, JSON.stringify(all))
  } catch { /* private window: the toggle still works for this page */ }
}

// ---- display helpers -----------------------------------------------------------------------------------------

export function money(value) {
  if (value == null || value === '' || !Number.isFinite(Number(value))) return 'unknown'
  const v = Number(value)
  return v > 0 && v < 0.01 ? '<$0.01' : `$${v.toFixed(2)}`
}

/** The default cap the server suggests: the estimate plus 25%, rounded up to the cent. */
export function defaultCap(usd) {
  const v = Number(usd)
  if (!Number.isFinite(v) || v <= 0) return 0
  return Math.ceil(v * 1.25 * 100 - 1e-9) / 100
}

/** Why a typed cap cannot be used, or '' when it can. */
export function capError(value, { hasSpend = true, spent = 0, above = null } = {}) {
  if (value === '' || value == null) return 'Enter a spending cap in US dollars.'
  const v = Number(value)
  if (!Number.isFinite(v) || v < 0) return 'Enter a cap of $0 or more.'
  if (v > MAX_CAP) return `Keep the cap at $${MAX_CAP} or less.`
  if (above != null && v <= Number(above)) return `Enter more than the current ${money(above)} cap.`
  if (hasSpend && v <= Number(spent || 0)) return spent ? `Enter more than the ${money(spent)} already spent.` : 'This plan spends on model calls; enter a cap above $0.'
  return ''
}

/** Spent against the cap, for the meter. */
export function meter(spent, cap) {
  const s = Math.max(0, Number(spent) || 0)
  const c = Number(cap)
  if (!Number.isFinite(c) || c <= 0) return { pct: 0, tone: 'ok', label: `${money(s)} spent`, value: s, max: 0 }
  const pct = Math.min(100, Math.round((s / c) * 100))
  return { pct, tone: pct >= 100 ? 'full' : pct >= 80 ? 'near' : 'ok', label: `${money(s)} of ${money(c)} cap`, value: Math.min(s, c), max: c }
}

export const STEP_LABELS = { waiting: 'Waiting', running: 'Running', done: 'Done', failed: 'Failed', skipped: 'Skipped' }
export const STATUS_LABELS = {
  needs_input: 'Needs details', awaiting_approval: 'Waiting for your approval', running: 'Running', paused: 'Paused',
  stopped: 'Stopped', done: 'Finished', failed: 'Could not finish'
}
export const COST_LABELS = { free: 'Free', outside: 'Contacts outside sites', spend: 'Spends' }
export const OPTION_LABELS = {
  resume: 'Resume', retry: 'Try again', skip: 'Skip this step', approve_step: 'Approve this step',
  raise_cap: 'Raise the cap', stop: 'Stop'
}

export function stepLabel(status) { return STEP_LABELS[status] || status || '' }
export function statusLabel(status) { return STATUS_LABELS[status] || status || '' }
export function costLabel(cost) { return COST_LABELS[cost] || cost || '' }

export function isActive(plan) { return plan?.status === 'running' }
export function isOpen(plan) { return OPEN.includes(plan?.status) }
export function isEnded(plan) { return ENDED.includes(plan?.status) }

/** How long to wait before the next poll (ms), or null to stop: fast while running, slow while paused. */
export function pollDelay(plan, failures = 0) {
  if (!plan) return null
  if (isEnded(plan)) return plan.caps_held ? Math.min(30000, 6000 * 2 ** Math.min(2, Math.max(0, failures))) : null
  const base = plan.status === 'running' ? 2000 : plan.status === 'paused' ? 6000 : null
  if (base == null) return null
  return Math.min(30000, base * 2 ** Math.min(4, Math.max(0, failures)))
}

/** The pause card's buttons, with the cap field when one of them raises the cap. */
export function pauseOptions(pause) {
  return (pause?.options || []).map((id) => ({ id, label: OPTION_LABELS[id] || id, primary: id !== 'stop' && id !== 'skip', needsCap: id === 'raise_cap' }))
}

/** Plan totals for the approval card. */
export function planTotals(plan) {
  const steps = (plan?.steps || []).filter((s) => s.status === 'waiting')
  return {
    steps: steps.length,
    spendSteps: steps.filter((s) => s.cost === 'spend').length,
    outsideSteps: steps.filter((s) => s.outside_notes?.length).length,
    calls: steps.reduce((n, s) => n + (Number(s.estimate?.calls) || 0), 0),
    usd: plan?.estimate?.usd ?? null,
    complete: plan?.estimate?.complete !== false
  }
}

/** One plain line of what a step will cost. */
export function stepCost(step) {
  if (step.cost === 'free') return 'Free'
  if (step.cost === 'outside') return 'Contacts outside sites'
  const est = step.estimate || {}
  if (est.usd == null) return 'Spends (cost known once it runs)'
  return `~${est.calls ?? '?'} model calls, about ${money(est.usd)}`
}

/** A step's one visible line on the plan card: its cost, people and reason, and a marker when it carries an
 * approved fallback (the fallback itself is in the card's (i)). */
export function stepLine(step) {
  return [step.cost === 'spend' ? stepCost(step) : '', step.people ? `${step.people} people` : '',
    step.fallback ? 'Has a fallback' : '', step.why].filter(Boolean).join(' · ')
}

/** The plan's missing inputs as a card for MissingInputsCard. */
export function inputCard(plan) {
  const fields = (plan?.inputs || []).filter((f) => !f.filled).map(({ filled, ...f }) => f)
  return { id: plan?.id, title: 'A few details before the plan can run', reason: 'Autopilot needs these to run every step. Nothing has run yet.', fields }
}

/** The steps that have not run, as the change form edits them. */
export function editableSteps(plan) {
  return (plan?.steps || []).filter((s) => s.status === 'waiting').map((s) => ({
    id: s.id, tool: s.tool, phase: s.phase, label: s.label, cost: s.cost, args: s.args || {},
    people: s.tool === 'market_test' ? (s.args?.config?.auto_personas ?? null) : null, remove: false
  }))
}

/** The change request from the edited rows: removed rows dropped, people counts written into market tests. */
export function changeSteps(rows) {
  return rows.filter((r) => !r.remove).map((r) => {
    let args = r.args || {}
    if (r.tool === 'market_test' && r.people != null && r.people !== '') {
      const n = Math.max(1, Math.min(500, Math.round(Number(r.people))))
      if (Number.isFinite(n)) args = { ...args, config: { ...(args.config || {}), auto_personas: n } }
    }
    return { id: r.id, tool: r.tool, phase: r.phase, args }
  })
}

/** The assistant line that introduces a new plan in the chat. */
export function planIntro(plan) {
  if (plan?.status === 'needs_input') return 'Autopilot drafted a plan for this goal. It needs a few details before you can approve it. Nothing has run yet.'
  const t = planTotals(plan)
  const cost = t.spendSteps ? ` It spends about ${money(t.usd)} on model calls.` : ' It makes no model calls that cost money.'
  return `Autopilot drafted a ${t.steps}-step plan for this goal.${cost} Review it and approve it once; nothing runs until you do.`
}

/** Seconds as a short duration. */
export function elapsed(from, to) {
  if (!from) return ''
  const s = Math.max(0, Math.round((to || Date.now() / 1000) - from))
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`
}
