// The all-experiments overview in the chat (components/workspace/chat/ExperimentsOverview.vue). Pure: shapes the
// /api/runs/insights payload (normalizeInsights) and the run index into a stat row and one sortable row per run.
// No network and no model calls.

const finite = (v) => typeof v === 'number' && Number.isFinite(v)
const arr = (v) => (Array.isArray(v) ? v : [])

export const DECISION_ORDER = { go: 0, iterate: 1, no_go: 2, unrecorded: 3 }

/**
 * { stats, rows } from insights (normalizeInsights output) and the run index (`runs`, newest first).
 * stats: runs, people, go, iterate, no_go, unrecorded, spend_usd, checked (runs checked against real people)
 * rows:  name, title, date, people, decision, rate (would buy %), n, spend (USD or null), grade, checked, n_real
 */
export function experimentsOverview(insights, runs = []) {
  const i = insights || {}
  const byName = new Map()
  const row = (name) => {
    if (!byName.has(name)) byName.set(name, { name, title: name, date: '', people: null, decision: 'unrecorded', rate: null, n: null, spend: null, grade: null, checked: false, n_real: null })
    return byName.get(name)
  }
  for (const r of arr(i.runs)) {
    if (!r?.name) continue
    Object.assign(row(r.name), {
      title: r.title || r.name, date: r.date || '', people: finite(r.people) ? r.people : null,
      decision: DECISION_ORDER[r.decision] != null ? r.decision : 'unrecorded'
    })
  }
  // runs the index knows but the insights did not read (a run still being written) keep their own fields
  for (const r of arr(runs)) {
    if (!r?.name || byName.has(r.name)) continue
    Object.assign(row(r.name), { title: r.title || r.name, people: finite(r.people) ? r.people : null, decision: decisionKey(r.decision) })
  }
  for (const x of arr(i.intent)) if (x?.run && byName.has(x.run)) Object.assign(byName.get(x.run), { rate: finite(x.rate) ? x.rate : null, n: finite(x.n) ? x.n : null })
  for (const x of arr(i.spend?.runs)) if (x?.run && byName.has(x.run) && finite(x.spent_usd)) byName.get(x.run).spend = x.spent_usd
  for (const x of arr(i.trust?.runs)) {
    if (!x?.run || !byName.has(x.run)) continue
    Object.assign(byName.get(x.run), { grade: x.grade || null, checked: !!x.calibrated, n_real: finite(x.n_real) ? x.n_real : null })
  }
  const rows = [...byName.values()]
  const count = (d) => rows.filter((r) => r.decision === d).length
  const spend = rows.reduce((s, r) => s + (r.spend || 0), 0)
  return {
    stats: {
      runs: rows.length,
      people: rows.reduce((s, r) => s + (r.people || 0), 0),
      go: count('go'), iterate: count('iterate'), no_go: count('no_go'), unrecorded: count('unrecorded'),
      spend_usd: finite(i.spend?.total_usd) && i.spend.total_usd > 0 ? i.spend.total_usd : Math.round(spend * 10000) / 10000,
      checked: rows.filter((r) => r.checked).length
    },
    rows
  }
}

/** A saved decision in any wording -> go / iterate / no_go / unrecorded (the same rule as the backend). */
export function decisionKey(value) {
  const d = typeof value === 'string' ? value.trim().toLowerCase() : ''
  if (!d) return 'unrecorded'
  if (/^(go|launch|proceed|scale)$/.test(d)) return 'go'
  if (/no.?go|stop|reject|kill/.test(d)) return 'no_go'
  return 'iterate'
}

export const SORT_KEYS = ['date', 'title', 'people', 'decision', 'rate', 'spend', 'checked']

/**
 * Rows sorted by `key` ('date' newest first by default). Missing values always sort last, whatever the direction,
 * and ties fall back to the newest run, then the name, so the order is stable.
 */
export function sortRows(rows, key = 'date', dir = key === 'title' || key === 'decision' ? 'asc' : 'desc') {
  const k = SORT_KEYS.includes(key) ? key : 'date'
  const sign = dir === 'asc' ? 1 : -1
  const value = (r) => {
    if (k === 'decision') return DECISION_ORDER[r.decision] ?? 3
    if (k === 'checked') return r.checked ? 1 : 0
    if (k === 'title') return String(r.title || r.name).toLowerCase()
    if (k === 'date') return r.date || null
    return finite(r[k]) ? r[k] : null
  }
  return [...arr(rows)].sort((a, b) => {
    const x = value(a), y = value(b)
    if (x == null && y != null) return 1
    if (y == null && x != null) return -1
    if (x != null && y != null && x !== y) return (x < y ? -1 : 1) * sign
    return String(b.date || '').localeCompare(String(a.date || '')) || String(a.name).localeCompare(String(b.name))
  })
}

/** "3 go · 5 iterate · 1 no-go" for the stat row (zeros left out; "No verdicts saved" when there are none). */
export function decisionMix(stats) {
  const s = stats || {}
  const parts = [[s.go, 'go'], [s.iterate, 'iterate'], [s.no_go, 'no-go']].filter(([n]) => n > 0).map(([n, w]) => `${n} ${w}`)
  return parts.length ? parts.join(' · ') : 'No verdicts saved'
}
