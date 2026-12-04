// Shapes a focus group (focus_group.json, written by backend/app/services/focus_group.py run_group) and a one-person
// answer (the ask_buyers "ask" result) for the in-chat cards in components/workspace/chat/. Pure: no network.

const arr = (v) => (Array.isArray(v) ? v : [])
const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const str = (v) => (typeof v === 'string' ? v.trim() : v == null ? '' : String(v))

export const VERDICT_SCALE = ['No', 'Probably not', 'Maybe', 'Probably yes', 'Yes, definitely']

/** A 1-5 private verdict -> its words on the saved scale, or '' when it was not recorded. */
export function verdictWord(v, scale = VERDICT_SCALE) {
  const s = arr(scale).length === 5 ? scale : VERDICT_SCALE
  return Number.isInteger(v) && v >= 1 && v <= 5 ? s[v - 1] : ''
}

/** 'up' | 'down' | 'same' | '' for a person's verdict before and after the discussion. */
export function moved(before, after) {
  if (!Number.isInteger(before) || !Number.isInteger(after)) return ''
  return after > before ? 'up' : after < before ? 'down' : 'same'
}

/**
 * The card's view of a focus group: topic, questions, people (before / after), the shift, the conformity flag and
 * themes with their quotes. `summary` is the chat artifact (shift and theme titles) used when the file is not loaded.
 */
export function focusGroupView(fg, summary = {}) {
  const f = fg && typeof fg === 'object' ? fg : {}
  const a = summary && typeof summary === 'object' ? summary : {}
  const scale = arr(f.verdict_scale).length === 5 ? f.verdict_scale : VERDICT_SCALE
  const guide = arr(f.guide).map(str).filter(Boolean)
  const askedGuide = arr(a.guide).map(str).filter(Boolean)
  const questions = guide.length ? guide : askedGuide
  const people = arr(f.participants).filter((p) => p && typeof p === 'object').map((p) => ({
    id: str(p.id), agentId: p.agent_id ?? null, segment: str(p.segment),
    before: verdictWord(p.pre, scale), after: verdictWord(p.post, scale), move: moved(p.pre, p.post),
    beforeText: str(p.pre_text), afterText: str(p.post_text)
  }))
  const sh = f.shift && typeof f.shift === 'object' ? f.shift : a.shift && typeof a.shift === 'object' ? a.shift : {}
  const n = num(sh.n) ?? 0
  const themes = arr(f.themes).length
    ? arr(f.themes).filter((t) => t && t.title).map((t) => ({ title: str(t.title), tone: ['positive', 'negative'].includes(t.tone) ? t.tone : 'mixed', who: arr(t.who).map(str), quote: str(t.quote) }))
    : arr(a.themes).map((t) => (typeof t === 'string' ? { title: t, tone: 'mixed', who: [], quote: '' } : null)).filter((t) => t && t.title)
  const transcript = arr(f.transcript).filter((t) => t && t.text).map((t) => ({ speaker: str(t.speaker), segment: str(t.segment), text: str(t.text), moderator: t.speaker === 'Moderator' }))
  return {
    topic: str(f.offer) || str(a.offer) || questions[0] || 'Moderated discussion',
    goal: str(f.goal) || str(a.goal),
    questions,
    people,
    shift: n ? {
      n, changed: num(sh.changed) ?? 0, before: num(sh.mean_pre), after: num(sh.mean_post),
      direction: num(sh.mean_pre) != null && num(sh.mean_post) != null ? (sh.mean_post > sh.mean_pre ? 'up' : sh.mean_post < sh.mean_pre ? 'down' : 'same') : '',
      converged: !!sh.conformity_flag, reading: str(sh.reading)
    } : null,
    themes,
    transcript,
    note: str(f.note)
  }
}

/** "3.1 → 3.6 (out of 5)" for the shift row. */
export function shiftText(shift) {
  if (!shift || shift.before == null || shift.after == null) return ''
  return `${shift.before} → ${shift.after} (out of 5)`
}

/** The in-chat answer of one person: { name, segment, id, question, reply, run } with safe strings, or null. */
export function personAnswer(artifact) {
  const a = artifact && typeof artifact === 'object' ? artifact : null
  if (!a) return null
  const reply = str(a.reply)
  if (!reply) return null
  const id = a.agent_id ?? a.id
  return {
    id: id == null ? '' : String(id), name: str(a.name) || (id != null ? `Person ${id}` : 'A simulated person'),
    segment: str(a.segment), question: str(a.question || a.message), reply, run: str(a.run),
    calls: num(a.calls) ?? 1, usd: num(a.usd)
  }
}
