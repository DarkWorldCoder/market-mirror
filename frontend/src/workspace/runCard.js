// Pure helpers for the in-chat run card (components/workspace/RunChatCard.vue) and the next-step chips under the
// latest answer. No network and no model calls: everything reads values that are already loaded.
import { decisionText, decisionTone, displayTitle, shortText } from './compareRuns.js'
import { sampleCount } from './charts.js'
import { plural } from './plural.js'
import { chipBehavior } from './chipAction.js'

/**
 * The run page's tabs (RunView.vue), same ids and order, so "Open full page" lands on the matching tab, then the two
 * sections the run page keeps inside Results (landing page analysis and brain response) as tabs of their own, so
 * nothing on the run page is page-only.
 */
export const RUN_CARD_TABS = [
  { id: 'results', label: 'Results' },
  { id: 'market', label: 'Audience & world' },
  { id: 'people', label: 'People' },
  { id: 'thinking', label: 'Buyer responses' },
  { id: 'activity', label: 'Activity' },
  { id: 'feed', label: 'Social feed' },
  { id: 'landing', label: 'Landing page' },
  { id: 'brain', label: 'Brain response' }
]
/** Run page tab for "Open full page": landing and brain live inside its Results tab. */
export const fullPageTab = (tab) => (tab === 'landing' || tab === 'brain' ? 'results' : tab)

/** The tabs a run shows: Brain response only when the run saved one (or it was asked for). */
export function cardTabs(files, current = '') {
  const have = new Set(Array.isArray(files) ? files : [])
  return RUN_CARD_TABS.filter((t) => t.id !== 'brain' || have.has('brain_response.json') || current === 'brain')
}

const TAB_ALIASES = {
  results: 'results', reports: 'results', report: 'results', highlights: 'results',
  market: 'market', audience: 'market', world: 'market', world_map: 'market', map: 'market',
  people: 'people', persons: 'people', personas: 'people', people_explorer: 'people',
  thinking: 'thinking', responses: 'thinking', buyers: 'thinking', survey: 'thinking', buyer_responses: 'thinking',
  activity: 'activity', timeline: 'activity', recorded_activity: 'activity',
  feed: 'feed', social: 'feed', social_feed: 'feed', 'social feed': 'feed',
  landing: 'landing', landing_page: 'landing', 'landing page': 'landing', landing_analysis: 'landing', teardown: 'landing',
  brain: 'brain', brain_response: 'brain', 'brain response': 'brain'
}

/** A view name from a link, the agent's open_view or an evidence label ("Social feed") -> a card tab id. */
export function tabForView(view) {
  const key = String(view || '').trim().toLowerCase()
  return TAB_ALIASES[key] || TAB_ALIASES[key.replace(/\s+/g, '_')] || 'results'
}

/** WAI-ARIA tabs keyboard model: arrows wrap, Home and End jump. Returns the next tab id, or null for other keys. */
export function moveTab(tabs, current, key) {
  const ids = (tabs || []).map((t) => t.id)
  if (!ids.length) return null
  const i = Math.max(0, ids.indexOf(current))
  if (key === 'ArrowRight') return ids[(i + 1) % ids.length]
  if (key === 'ArrowLeft') return ids[(i - 1 + ids.length) % ids.length]
  if (key === 'Home') return ids[0]
  if (key === 'End') return ids[ids.length - 1]
  return null
}

const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const pct = (v) => `${Math.round(v * 10) / 10}%`

/**
 * Who took part, from the saved files. A run can hold simulated people (personas, the buyers) and accounts (the
 * brand, communities and other graph entities that post in the social rounds). The people are the persona_index rows
 * with kind "persona"; a run made from a seed document alone has accounts and no people.
 *
 * `index` is config.json's persona_index when it was read: an array, even an empty one, means "known". Without it the
 * summary's marketing.people counts the people and summary.agents everyone in the social run.
 * Returns { people, accounts, agents }; people and accounts are null when the files cannot tell them apart.
 */
export function runAudience({ summary = null, people = null, index = undefined } = {}) {
  const s = summary || {}
  const agentsSaved = num(s.agents) ?? (Array.isArray(s.agents) ? s.agents.length : null)
  if (Array.isArray(index)) {
    const persons = index.filter((r) => (r?.kind || 'persona') === 'persona').length
    // an index without rows (a seed-only run): everyone in the social run is an account
    const accounts = index.length ? index.length - persons : (agentsSaved ?? num(people) ?? 0)
    return { people: persons, accounts, agents: index.length || accounts }
  }
  const mkPeople = num(s.marketing?.people)
  if (mkPeople != null) {
    const agents = Math.max(agentsSaved ?? mkPeople, mkPeople)
    return { people: mkPeople, accounts: agents - mkPeople, agents }
  }
  return { people: null, accounts: null, agents: agentsSaved ?? num(people) }
}

/** The headline count: "1,008 people", "14 accounts" (no buyers) or "24 agents" (people and accounts), or null. */
export function audienceNumber(audience) {
  const fmt = (n) => Number(n).toLocaleString('en-US')
  const a = audience || {}
  if (a.people) return { key: 'people', value: fmt(a.people), label: plural(a.people, { one: 'person', other: 'people' }) }
  if (a.people === 0 && a.accounts) return { key: 'accounts', value: fmt(a.accounts), label: plural(a.accounts, { one: 'account', other: 'accounts' }), note: 'not buyers' }
  if (a.people == null && a.agents) return { key: 'agents', value: fmt(a.agents), label: plural(a.agents, { one: 'agent', other: 'agents' }), note: 'people and accounts' }
  return null
}

/**
 * The card header from GET /api/runs/<name>: verdict and key numbers. Every number is simulated and says so;
 * small samples read as counts ("3 of 28"), as on the run page. Pass config.json's persona_index as `index` once it
 * is loaded, so a seed-only run reads "14 accounts" rather than "14 people".
 */
export function runCardStats(detail, { index } = {}) {
  const summary = detail?.summary || {}
  const mk = summary.marketing || {}
  const overall = mk.overall || {}
  const decision = summary.decision?.decision || detail?.decision || ''
  const audience = runAudience({ summary, people: detail?.people, index })
  const segments = Array.isArray(mk.by_segment) ? mk.by_segment.filter((s) => s && s.key != null).length : null
  const answered = Number.isInteger(overall.n) ? overall.n : audience.people
  // each number also carries `tick`, the same value as a number for a counting tile (fx StatTile / NumberTicker)
  const numbers = []
  const who = audienceNumber(audience)
  if (who) numbers.push({ ...who, tick: { value: who.key === 'people' ? audience.people : who.key === 'accounts' ? audience.accounts : audience.agents } })
  if (segments) numbers.push({ key: 'segments', value: String(segments), label: plural(segments, { one: 'segment', other: 'segments' }), tick: { value: segments } })
  for (const [key, label] of [['convert_yes', 'would buy'], ['convert_maybe', 'maybe'], ['convert_no', 'would not']]) {
    const v = num(overall[key])
    if (v == null) continue
    const small = sampleCount(v, answered)
    const rounded = Math.round(v * 10) / 10
    numbers.push(small
      ? { key, value: small.text, label, note: small.pct, tick: { value: small.count, suffix: ` of ${small.n}` } }
      : { key, value: pct(v), label, tick: { value: rounded, format: 'percent', decimals: Number.isInteger(rounded) ? 0 : 1 } })
  }
  const heading = runHeading(detail)
  return {
    title: heading.title,
    folder: heading.folder,
    decision,
    decisionLabel: decision ? decisionText(decision) : '',
    tone: decision ? decisionTone(decision) : '',
    summary: summary.decision?.summary || '',
    audience,
    numbers
  }
}

// a saved title that is only a file or folder name ("csca_mirofish_seed"): no spaces, words joined by _ . or -
const identifierLike = (v) => /^[\w.-]+$/.test(v) && /[_.-]/.test(v)
const firstSentence = (v) => String(v || '').trim().split(/(?<=[.!?:])\s|\n/)[0].trim()

/**
 * The run's heading: the saved title or project name, or, when those are only a folder name, the first sentence of
 * the question the run was asked, shortened. `folder` is the run folder, shown muted as an id.
 */
export function runHeading(detail) {
  const summary = detail?.summary || {}
  const folder = String(detail?.name || '')
  const saved = [detail?.title, summary.project_name, summary.report_title].map((v) => String(v || '').trim()).filter(Boolean)
  const readable = saved.find((v) => !identifierLike(v))
  if (readable) return { title: readable, folder, fromBrief: false }
  const brief = firstSentence(summary.simulation_requirement)
  if (brief) return { title: brief.length <= 90 ? brief : `${brief.slice(0, 90).replace(/\s+\S*$/, '').replace(/[\s,:;(-]+$/, '')}…`, folder, fromBrief: true }
  const raw = saved[0] || folder
  return { title: raw.replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim().replace(/^./, (c) => c.toUpperCase()), folder, fromBrief: false }
}

const LIVE = /^(running|preparing|processing|in_progress|queued)$/i

/**
 * Whether a run is running now, from GET /api/runs/<name>. A saved "running" status is only a record, and
 * run_status.json is written only when the run's results are collected, so the manifest decides too:
 * - `unfinished`: run_manifest.json has a start and no finish or error, so the CLI may still be working.
 * - `live`: running or unfinished, not finished, and its simulation is on this backend or the run folder changed in
 *   the last `freshMinutes` (the later of updated_at and the folder's mtime; updated_at alone is the start time).
 * - `poll`: refresh often (every few seconds) while live, or while unfinished and the folder changed in the last
 *   `pollMinutes` (about 2 hours). A CLI killed by SIGKILL, sleep or the OOM killer never writes a finish or an error,
 *   so past that the page polls slowly and refreshes when the tab becomes visible.
 * `label` is '' for a finished run; a stale running status reads "Not running now".
 */
export const POLL_FRESH_MINUTES = 120
export function savedStatus(detail, now = Date.now(), freshMinutes = 15, pollMinutes = POLL_FRESH_MINUTES) {
  const manifest = detail?.manifest && typeof detail.manifest === 'object' ? detail.manifest : {}
  const status = String(detail?.status || detail?.summary?.runner_status || manifest.status || '')
  const parsed = Date.parse(detail?.updated_at || '')
  const mtime = num(detail?.mtime) != null ? detail.mtime * 1000 : NaN
  const changed = Math.max(Number.isFinite(parsed) ? parsed : -Infinity, Number.isFinite(mtime) ? mtime : -Infinity)
  const fresh = Number.isFinite(changed) && now - changed < freshMinutes * 60000
  const finished = !!manifest.finished_at
  const unfinished = !!manifest.started_at && !finished && !manifest.error
  const recordedRunning = LIVE.test(status)
  const live = (recordedRunning || unfinished) && !finished && (detail?.simulation_on_backend === true || fresh)
  const recent = detail?.simulation_on_backend === true || (Number.isFinite(changed) && now - changed < pollMinutes * 60000)
  // the date shown is the run's own record (finish, else start); the folder's mtime only when there is none
  const saved = Number.isFinite(parsed) ? parsed : mtime
  return {
    status,
    live,
    unfinished,
    poll: live || (unfinished && recent),
    stale: recordedRunning && !live,
    label: live ? 'Running now' : unfinished ? 'Not finished' : recordedRunning ? 'Not running now' : '',
    savedAt: Number.isFinite(saved) ? new Date(saved) : null
  }
}

/** Whether a loaded run may be kept in a page cache: a run still running or unfinished is read again each time. */
export function shouldCacheRun(detail, now = Date.now()) {
  return !savedStatus(detail, now).poll
}

/** A failed run load: 'missing' when the server says the run does not exist, otherwise 'error' (offline, refused). */
export function loadProblem(message) {
  return /unknown run|not found|no such run|\(404\)/i.test(String(message || '')) ? 'missing' : 'error'
}

/** The page URL query for a selected run page tab. Results is the default, so it leaves ?view= out. */
export function queryForTab(query, tab) {
  const next = { ...(query || {}) }
  if (!tab || tab === 'results') delete next.view
  else next.view = tab
  return next
}

/** The file "Download report" saves: the plain-language report first, then the structured ones. */
export function reportDownloadFile(files) {
  const have = new Set(Array.isArray(files) ? files : [])
  return ['market_report.md', 'report.md', 'market_report.json', 'summary.json'].find((f) => have.has(f)) || ''
}

/** The saved report the Results tab reads (it has a plain-language layout in reportPresentation.js). */
export function resultsFile(files) {
  const have = new Set(Array.isArray(files) ? files : [])
  return ['summary.json', 'market_report.json'].find((f) => have.has(f)) || ''
}

export function hasFeed(files) {
  return (Array.isArray(files) ? files : []).some((f) => /^(feed_story|timeline|feed_test)\.json$|^posts_\w+\.json$/.test(f))
}

const VERDICTS = ['yes', 'maybe', 'no']

/** Survey answers as readable rows: who, their verdict and their own words. Rows without words are left out. */
export function buyerResponses(survey, verdict = '') {
  const rows = []
  for (const r of Array.isArray(survey?.responses) ? survey.responses : []) {
    const a = r?.answer || {}
    const v = String(a.would_convert || '').toLowerCase()
    const said = a.quote || a.texts?.purchase || ''
    if (!said && !a.main_objection) continue
    if (verdict && v !== verdict) continue
    rows.push({
      id: String(r.agent_id ?? rows.length),
      who: r.name || `Person ${r.agent_id ?? rows.length + 1}`,
      verdict: VERDICTS.includes(v) ? v : '',
      said,
      objection: a.main_objection || '',
      change: a.would_change_mind || ''
    })
  }
  return rows
}

/** How many answers said yes, maybe and no (from every response, with or without words). */
export function verdictCounts(survey) {
  const out = { yes: 0, maybe: 0, no: 0 }
  for (const r of Array.isArray(survey?.responses) ? survey.responses : []) {
    const v = String(r?.answer?.would_convert || '').toLowerCase()
    if (v in out) out[v]++
  }
  return out
}

/** Recorded actions per round, in round order, with a 0-100 share of the busiest round for the bar width. */
export function activityRounds(timeline) {
  const rows = (Array.isArray(timeline) ? timeline : [])
    .filter((r) => num(r?.round_num) != null && num(r?.total_actions) != null && r.total_actions >= 0)
    .sort((a, b) => a.round_num - b.round_num)
  const max = Math.max(1, ...rows.map((r) => r.total_actions))
  return rows.map((r) => ({ round: r.round_num, total: r.total_actions, active: num(r.active_agents_count), share: Math.round((r.total_actions / max) * 100) }))
}

const ACTION_LABELS = { CREATE_POST: 'posts', CREATE_COMMENT: 'comments', LIKE_POST: 'post likes', LIKE_COMMENT: 'comment likes', DISLIKE_POST: 'dislikes', REPOST: 'reposts', QUOTE_POST: 'quotes', FOLLOW: 'follows', SEARCH_POSTS: 'searches' }

/** The most active people, leaving out "did nothing", with their top actions in words. */
export function topActors(stats, n = 6) {
  const rows = Array.isArray(stats) ? stats : Array.isArray(stats?.agents) ? stats.agents : []
  return rows
    .map((r) => {
      const types = Object.entries(r?.action_types || {}).filter(([k, v]) => k !== 'DO_NOTHING' && num(v) && v > 0)
      const acted = types.reduce((sum, [, v]) => sum + v, 0)
      return { id: String(r?.agent_id ?? ''), who: r?.agent_name || `Person ${r?.agent_id}`, acted, detail: types.sort((a, b) => b[1] - a[1]).slice(0, 3).map(([k, v]) => `${v} ${ACTION_LABELS[k] || k.toLowerCase().replaceAll('_', ' ')}`).join(', ') }
    })
    .filter((r) => r.acted > 0)
    .sort((a, b) => b.acted - a.acted)
    .slice(0, n)
}

/** Total actions by type across the run, biggest first, without "did nothing". */
export function actionMix(timeline) {
  const totals = {}
  for (const r of Array.isArray(timeline) ? timeline : []) {
    for (const [k, v] of Object.entries(r?.action_types || {})) if (k !== 'DO_NOTHING' && num(v)) totals[k] = (totals[k] || 0) + v
  }
  return Object.entries(totals).sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ key: k, label: ACTION_LABELS[k] || k.toLowerCase().replaceAll('_', ' '), count: v }))
}

/** Other saved runs to compare with, newest first (the run index is newest first). */
export function compareChoices(runs, current, limit = 8) {
  return (Array.isArray(runs) ? runs : []).filter((r) => r?.name && r.name !== current).slice(0, limit)
    .map((r) => ({ name: r.name, title: shortText(displayTitle(r.title || r.name), 48), decision: r.decision || '' }))
}

/**
 * Next-step chips for a run shown in the chat. `cost: 'free'` chips are answered from saved files without a model
 * call; `cost: 'approval'` chips go to the chat agent as a message, and the agent asks for approval (with a cost
 * estimate) before any paid step runs. Chips never start paid work themselves.
 */
export function nextStepChips({ run, title = '', runs = [], files = [], summary = null, exclude = [] } = {}, limit = 4) {
  if (!run) return []
  const skip = new Set(exclude)
  const mk = summary?.marketing || {}
  const label = shortText(displayTitle(title || run), 40)
  const chips = []
  if (mk.objections?.length) chips.push({ id: 'why-no', label: 'Why did people say no?', prompt: 'Why did people say no?', query: 'objections', run, cost: 'free', kind: 'local' })
  if (files.includes('config.json')) chips.push({ id: 'map', label: 'Show the world map', prompt: 'Show the world map', run, cost: 'free', kind: 'view', tab: 'market' })
  const other = compareChoices(runs, run, 1)[0]
  if (other) chips.push({ id: 'compare', label: 'Compare with the last run', prompt: `Compare ${label} with ${other.title}`, run, other: other.name, cost: 'free', kind: 'compare' })
  if (mk.pricing || mk.offer) chips.push({ id: 'cheaper', label: 'Test a cheaper price', prompt: `Test a cheaper price for ${label}: <new price, for example $7 a month>. Plan a rerun of the buyer survey at that price, and show me the cost before anything runs.`, run, cost: 'approval', kind: 'agent', behavior: 'fill' })
  if (mk.by_segment?.length > 1) chips.push({ id: 'segments', label: 'Which audience should we target?', prompt: 'Which audience should we target?', query: 'segment', run, cost: 'free', kind: 'local' })
  if (hasFeed(files)) chips.push({ id: 'feed', label: 'Show the social feed', prompt: 'Show the social feed', run, cost: 'free', kind: 'view', tab: 'feed' })
  chips.push({ id: 'follow-up', label: 'Ask the buyers a follow-up', prompt: `Ask the simulated buyers from ${label} this follow-up question: <your question>. Show me the cost before anything runs.`, run, cost: 'approval', kind: 'agent', behavior: 'fill' })
  // keep one paid idea in view when there is room, so the free ones do not crowd it out
  for (const c of chips) if (!c.behavior) c.behavior = chipBehavior(c)
  const fit = chips.filter((c) => !skip.has(c.id))
  const free = fit.filter((c) => c.cost === 'free'), paid = fit.filter((c) => c.cost !== 'free')
  return [...free.slice(0, Math.max(limit - 1, limit - paid.length)), ...paid].slice(0, limit)
}

/** Text for the assistant message that carries a run card. */
export function runCardIntro(tab, title) {
  const name = shortText(displayTitle(title), 60)
  const what = { results: 'the results', market: 'the audience and the world map', people: 'the simulated people', thinking: 'what the buyers said', activity: 'the recorded activity', feed: 'the social feed', landing: 'the landing page analysis', brain: 'the predicted brain response' }[tab] || 'the results'
  return `This is ${what} for **${name}**, read from the saved run with no model call. Use the tabs to look around. Every number comes from simulated buyers.`
}

/** What the user's message says when a saved view opens in the chat (also used to find a chat that shows it). */
export const EVIDENCE_PROMPTS = {
  results: 'Show the results',
  market: 'Show the audience and world map',
  people: 'Show the people',
  thinking: 'Show what the buyers said',
  activity: 'Show the recorded activity',
  feed: 'Show the social feed',
  landing: 'Show the landing page analysis',
  brain: 'Show the brain response'
}
export function evidencePrompt(tab) { return EVIDENCE_PROMPTS[tabForView(tab)] }

/**
 * A typed or chip message about the selected run that the saved files answer without a model call, or null.
 * Kept to near-exact phrases, so ordinary questions still go to the chat agent.
 */
export function localRunIntent(text) {
  const t = String(text || '').trim().toLowerCase().replace(/[?.!]+$/, '')
  if (/^why did (people|buyers|they) (say no|not buy|walk away)$|^(show|what were) the (top )?objections$/.test(t)) return { kind: 'objections', tab: 'thinking', verdict: 'no' }
  if (/^which (audience|segment) should (we|i) target$|^(which|what) (audience|segment) (is|was) (best|strongest)$/.test(t)) return { kind: 'segments', tab: 'market' }
  // [chat-inline] the run page's other Results sections, answered from summary.json in the chat. `needsRun`: only
  // about the run the chat has selected; with none selected "show saved reports" lists the runs instead and the
  // others go to the agent, so an answer never comes from the newest run without saying so
  if (/^(show|open|view|what is|what's|explain)( me)? (the )?(buyer |purchase |conversion |simulated |signup |sign-up )?funnel$|^where (did|do) (people|buyers|they) (drop|drop off|leave|stop)$/.test(t)) return { kind: 'funnel', tab: 'results', needsRun: true }
  if (/^(show|open|view|what is|what's)( me)? (the )?(pricing|price (check|test|results|sensitivity)|price points?|willingness to pay)$|^(what|how much) (would|will) (people|buyers|they) pay$/.test(t)) return { kind: 'pricing', tab: 'results', needsRun: true }
  if (/^(show|open|list|view)( me)? (the |all )?(reports|report files|downloads|files)$|^download (the )?(full )?report$/.test(t)) return { kind: 'reports', tab: 'results', needsRun: true }
  const view = /^(show|open|view|explore) (me )?(the )?(results|world map|audience( and world map)?|3d world and audience|what the buyers said|buyer responses|(recorded )?activity|social feed|all reports|people|every simulated person|landing page analysis|brain response)$/.exec(t)
  if (!view) return null
  const what = view[4]
  const tab = /people|person/.test(what) ? 'people' : /world|audience/.test(what) ? 'market' : /buyer/.test(what) ? 'thinking' : /activity/.test(what) ? 'activity' : /feed/.test(what) ? 'feed' : /landing/.test(what) ? 'landing' : /brain/.test(what) ? 'brain' : 'results'
  return { kind: 'view', tab }
}

const fmtPct = (v) => `${Math.round(v * 10) / 10}%`

/** "Show the funnel" from summary.json: each step with its count and share of the first step. */
export function funnelAnswer(summary) {
  const rows = (Array.isArray(summary?.marketing?.funnel) ? summary.marketing.funnel : [])
    .map((r) => (Array.isArray(r) ? { label: r[0], n: r[1] } : r)).filter((r) => r && r.label && num(r.n) != null)
  if (!rows.length) return 'This run saved no buyer funnel. The results and saved reports are below.'
  const top = rows[0].n || 0
  const lines = rows.map((r, i) => `${i + 1}. **${r.label}**: ${Number(r.n).toLocaleString('en-US')}${top && i ? ` (${fmtPct((r.n / top) * 100)} of ${String(rows[0].label).toLowerCase()})` : ''}`)
  const drop = rows.slice(1).map((r, i) => ({ from: rows[i], to: r, lost: rows[i].n ? 1 - r.n / rows[i].n : 0 })).sort((a, b) => b.lost - a.lost)[0]
  const note = drop && drop.lost > 0 ? `The biggest drop is from **${drop.from.label}** to **${drop.to.label}** (${fmtPct(drop.lost * 100)} stop there).` : ''
  return ['The buyer funnel from the saved run (no model call):', '', ...lines, ...(note ? ['', note] : [])].join('\n')
}

/** "Show the pricing" from summary.json: the acceptable range, the optimal price and each audience's thresholds. */
export function pricingAnswer(summary, currency = '') {
  const p = summary?.marketing?.pricing
  if (!p || typeof p !== 'object') return 'This run saved no price check. The results and saved reports are below.'
  const money = (v) => (num(v) == null ? '' : `${currency ? `${currency} ` : ''}${Number(v.toFixed(2))}`)
  const head = [p.acceptable_low != null && p.acceptable_high != null ? `Acceptable range: **${money(p.acceptable_low)} to ${money(p.acceptable_high)}**` : '',
    p.optimal != null ? `Optimal price: **${money(p.optimal)}**` : ''].filter(Boolean)
  const segs = (Array.isArray(p.by_segment) ? p.by_segment : []).filter((r) => r && r.key).slice(0, 6)
    .map((r) => `- **${r.key}**${Number.isInteger(r.n) ? ` (${r.n.toLocaleString('en-US')} people)` : ''}: cheap at ${money(r.cheap) || '–'}, expensive at ${money(r.expensive) || '–'}, too expensive at ${money(r.too_expensive) || '–'}`)
  if (!head.length && !segs.length) return 'This run saved a price check without price points. The saved reports are below.'
  return ['What buyers would pay, from the saved run (no model call):', '', ...head.map((h) => `- ${h}`), ...(segs.length ? ['', 'By audience:', ...segs] : [])].join('\n')
}

/** "Why did people say no?" from summary.json: the saved objections in order, labelled simulated. */
export function objectionAnswer(summary) {
  const rows = (summary?.marketing?.objections || []).filter((o) => o && o.label && num(o.share) != null).slice(0, 4)
  if (!rows.length) return 'This run saved no objections. The answers from each simulated buyer are below.'
  const lines = rows.map((o, i) => `${i + 1}. **${o.label}**: ${fmtPct(o.share)}${num(o.count) != null ? ` (${Number(o.count).toLocaleString('en-US')} people)` : ''}`)
  return ['The main reasons simulated buyers gave for holding back, from the saved run (no model call):', '', ...lines, '', 'Simulated: read the order, not the exact sizes. Their own words are below, filtered to the people who said no.'].join('\n')
}

/** "Which audience should we target?" from summary.json: segments by would-buy, with sizes and a close-call note. */
export function segmentAnswer(summary) {
  const rows = (summary?.marketing?.by_segment || []).filter((s) => s && s.key != null && num(s.convert_yes) != null)
    .sort((a, b) => b.convert_yes - a.convert_yes)
  if (!rows.length) return 'This run saved no audience breakdown, so there is nothing to rank yet.'
  const lines = rows.slice(0, 4).map((s, i) => `${i + 1}. **${s.key}**: ${fmtPct(s.convert_yes)} would buy${Number.isInteger(s.n) ? ` (${s.n.toLocaleString('en-US')} people)` : ''}`)
  const [a, b] = rows
  const close = b && (a.convert_yes - b.convert_yes < 3 || (Number.isInteger(a.n) && a.n < 10))
  const note = close
    ? `Close call: **${a.key}** leads by less than 3 points or has few people, so treat the order as a hint and check it with real people.`
    : `**${a.key}** leads in this simulated run. Gaps between simulated audiences tend to run larger than real ones, so check it with real people before you shift budget.`
  return ['Audiences ranked by simulated would-buy, from the saved run (no model call):', '', ...lines, '', note].join('\n')
}

/** The saved run an assistant message is about (run card, older evidence views, artifacts, agent cards), or ''. */
export function messageRun(m) {
  if (!m || m.role !== 'assistant') return ''
  const card = (m.agent?.cards || []).find((c) => c?.type === 'artifact' && c.run)
  return m.run_card?.run || m.audience_run || m.reportBrowser?.run || (m.artifacts || []).find((a) => a?.run)?.run || card?.run || ''
}

/** Chips not worth offering under a message that already shows the same thing. */
export function shownChips(m) {
  const out = []
  const tab = m?.run_card?.tab
  if (tab === 'market' || m?.audience_run) out.push('map')
  if (tab === 'feed') out.push('feed')
  if (m?.run_card?.verdict === 'no') out.push('why-no')
  if (m?.run_card?.focus === 'segments') out.push('segments')
  return out
}
