// [advisor] The advice card's browser side: fetch from /api/advisor (free, saved files only) and the pure helpers the
// AdviceCard and the suggestion chips use. The server decides every idea's cost class; these helpers only show it.
import { api } from './api.js'

export function fetchAdvice({ run = '', scope = 'auto', signal } = {}) {
  const q = new URLSearchParams()
  if (run) q.set('run', run)
  if (scope && scope !== 'auto') q.set('scope', scope)
  const qs = q.toString()
  return api(`/api/advisor${qs ? `?${qs}` : ''}`, { signal })
}

/** "/advise", "/advise all", "/advise workspace", "/advise my_run": which advice to show. */
export function adviceRequest(rest = '', { runs = [], run = '' } = {}) {
  const words = String(rest || '').trim()
  if (/^(all|workspace|every|across|everything)\b/i.test(words)) return { scope: 'workspace', run: '' }
  const named = (runs || []).find((r) => r?.name && (r.name === words || String(r.title || '').toLowerCase() === words.toLowerCase()))
  // a typed run name is used even before the run list has loaded; the server checks that it exists
  const typed = !named && /^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$/.test(words) ? words : ''
  const pick = named?.name || typed || run || runs?.[0]?.name || ''
  return pick ? { scope: 'run', run: pick } : { scope: 'workspace', run: '' }
}

/**
 * How a chip acts on click. A chip that still needs words from the user (a price, a message, a link), or whose prompt
 * quotes text read from the run's files (`run_text`: an idea title, an objection or segment name), fills the composer
 * so the person reads it first; only a complete request with no run text may send. Spend always reaches the approval
 * card, because the chat agent asks before any paid step. Same field name as the shared chip helper
 * (`action: 'fill' | 'send'`).
 */
export function chipAction(chip) {
  if (!chip || typeof chip !== 'object') return 'fill'
  if (chip.action === 'fill' || chip.needs || chip.run_text) return 'fill'
  return chip.action === 'send' ? 'send' : 'fill'
}

/** The run-card action a chip turns into (ChatWorkspace's runCardAction already handles both). */
export function chipRunAction(chip, fallbackRun = '') {
  const prompt = String(chip?.prompt || '')
  if (!prompt) return null
  if (chipAction(chip) === 'fill') return { type: 'feature', feature: { id: `advisor-${chip.id || 'chip'}`, prompt } }
  const run = chip.run || fallbackRun
  return run ? { type: 'agent-prompt', run, prompt } : { type: 'feature', feature: { id: `advisor-${chip.id || 'chip'}`, prompt } }
}

export function costText(item) {
  if (!item) return ''
  if (item.cost !== 'spend') return 'Free'
  const usd = item.estimate?.usd, calls = item.estimate?.calls
  if (typeof usd !== 'number' || !Number.isFinite(usd)) return 'Asks first'
  // a real cost never reads $0.00: calls that round to nothing read "under $0.01"
  if (Number(calls) > 0 && usd < 0.01) return 'Asks first · under $0.01'
  return `Asks first · about $${usd.toFixed(2)}`
}

export function chipTitle(chip) {
  if (chip?.cost === 'spend') return 'Uses model calls. You see the cost and approve it first.'
  return chipAction(chip) === 'fill' ? 'Free. Fills the message box so you can add the details.' : 'Free. Runs from saved files.'
}

const fmt = (v, d = 1) => (typeof v === 'number' && Number.isFinite(v) ? `${Math.round(v * 10 ** d) / 10 ** d}` : '')

/** "25% ± 9.6" (the number with its margin), or a range for prices. */
export function valueText(item) {
  if (!item) return ''
  if (item.area === 'price') return item.range ? `${fmt(item.range[0], 2)}–${fmt(item.range[1], 2)}` : fmt(item.value, 2)
  const v = fmt(item.value)
  if (!v) return ''
  const unit = String(item.unit || '').startsWith('%') ? '%' : ''
  // a shrunk value is a rough point estimate (marked ~); its ± is the answered share's full margin
  return `${item.rough ? '~' : ''}${v}${unit}${typeof item.margin === 'number' ? ` ± ${fmt(item.margin)}` : ''}`
}

export const AREA_LABELS = { message: 'Message', creative: 'Ad', audience: 'Audience', price: 'Price', objection: 'Objection', dropoff: 'Drop-off', focus_group: 'Focus group' }
export function areaLabel(area) { return AREA_LABELS[area] || String(area || '').replaceAll('_', ' ') }

export const GRADE_TEXT = { A: 'Firm enough to act on', B: 'A solid direction', C: 'A direction only', D: 'A sketch' }

/** The few lines worth reading in the Confidence section: flags first, then fit warnings, then the rest. */
// lines a short list must never push out: a failed guardrail, no real check, weak market coverage, a derived call
const MUST_KEEP = /guardrail|real answers|represent less well|derived/i

export function trustLines(conf, limit = 4) {
  const lines = (Array.isArray(conf?.do_not_trust) ? conf.do_not_trust : []).filter(Boolean)
  const first = lines.filter((l) => MUST_KEEP.test(l))
  return [...first, ...lines.filter((l) => !MUST_KEEP.test(l))].slice(0, Math.max(limit, first.length))
}

/** Advisor chips under an agent turn (sent on `done`), with at most 3 and only the known fields. */
export function turnChips(turn) {
  const raw = Array.isArray(turn?.chips) ? turn.chips : []
  return raw.filter((c) => c && c.label && c.prompt).slice(0, 3)
    .map((c) => ({ id: String(c.id || c.label), label: String(c.label), prompt: String(c.prompt), cost: c.cost === 'spend' ? 'spend' : 'free', action: chipAction(c), run_text: !!c.run_text, run: c.run || '', estimate: c.estimate || null }))
}
