import test from 'node:test'
import assert from 'node:assert/strict'
import { audienceNumber, loadProblem, queryForTab, runAudience, runCardStats, runHeading, savedStatus } from '../runCard.js'
import { answerChartHeight, barsHeight, intentOption, peopleOption, peopleRows, segmentsOption, sharedIntentMax, showsIntentStep } from '../charts.js'
import { roundTotals, splitAgents, actionsByRound } from '../responses.js'
import { presentReport } from '../reportPresentation.js'

globalThis.document = { querySelector: () => ({}), documentElement: {} }
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' })

// a seed-only run (csca): 14 agents in the social run, no persona_index, no survey
const csca = { name: 'csca', title: 'csca_mirofish_seed', people: 14, summary: { agents: 14, project_name: 'csca_mirofish_seed', simulation_requirement: 'Simulate students (17–22) and parents in Nepal scrolling Facebook. Agents should comment.' } }
const mixed = { name: 'mixed_small', title: 'Fitloop mixed market check', people: 12, summary: { agents: 24, marketing: { people: 12, overall: { n: 12, convert_yes: 0, convert_maybe: 75, convert_no: 25 } } } }

test('people and accounts are told apart, so a seed-only run never reads as simulated people', () => {
  assert.deepEqual(runAudience({ summary: csca.summary, people: 14, index: [] }), { people: 0, accounts: 14, agents: 14 })
  assert.deepEqual(runAudience({ summary: csca.summary, people: 14 }), { people: null, accounts: null, agents: 14 })
  assert.deepEqual(runAudience({ summary: mixed.summary }), { people: 12, accounts: 12, agents: 24 })
  const index = [{ agent_id: 1, kind: 'persona' }, { agent_id: 2 }, { agent_id: 3, kind: 'community' }, { agent_id: 4, kind: 'graph' }]
  assert.deepEqual(runAudience({ summary: {}, index }), { people: 2, accounts: 2, agents: 4 })
  assert.deepEqual(audienceNumber({ people: 0, accounts: 14 }), { key: 'accounts', value: '14', label: 'accounts', note: 'not buyers' })
  assert.deepEqual(audienceNumber({ people: null, accounts: null, agents: 24 }), { key: 'agents', value: '24', label: 'agents', note: 'people and accounts' })
  assert.equal(audienceNumber({ people: 1 }).label, 'person')
  assert.equal(audienceNumber({ people: 1008 }).value, '1,008')
  assert.equal(audienceNumber({}), null)
})

test('the card and the page show the same numbers, with would not next to maybe', () => {
  const page = runCardStats(csca, { index: [] })
  assert.deepEqual(page.numbers.map((n) => [n.value, n.label]), [['14', 'accounts']])
  const card = runCardStats(csca)
  assert.deepEqual(card.numbers.map((n) => [n.value, n.label]), [['14', 'agents']])
  const small = runCardStats(mixed)
  assert.deepEqual(small.numbers.map((n) => [n.value, n.label]), [['12', 'people'], ['0 of 12', 'would buy'], ['9 of 12', 'maybe'], ['3 of 12', 'would not']])
})

test('a heading that is only a folder name falls back to the brief, with the folder kept as an id', () => {
  assert.deepEqual(runHeading(csca), { title: 'Simulate students (17–22) and parents in Nepal scrolling Facebook.', folder: 'csca', fromBrief: true })
  assert.equal(runHeading(mixed).title, 'Fitloop mixed market check')
  assert.equal(runHeading({ name: 'x', title: 'big_test_run' }).title, 'Big test run')
  assert.equal(runHeading({ name: 'plain' }).title, 'Plain')
  assert.equal(runHeading({ name: 'r', title: 'a_b', summary: { simulation_requirement: 'Simulate students and parents in Nepal, Bangladesh and Indonesia scrolling Facebook and Instagram and seeing ads' } }).title, 'Simulate students and parents in Nepal, Bangladesh and Indonesia scrolling Facebook and…')
})

test('a saved running status is only live while the run is on this backend or fresh', () => {
  const now = Date.parse('2026-12-04T12:00:00Z')
  const old = { status: 'running', updated_at: '2026-10-20T10:22:28', simulation_on_backend: false }
  assert.deepEqual({ ...savedStatus(old, now), savedAt: null }, { status: 'running', live: false, unfinished: false, poll: false, stale: true, label: 'Not running now', savedAt: null })
  assert.equal(savedStatus({ ...old, simulation_on_backend: true }, now).live, true)
  assert.equal(savedStatus({ status: 'running', updated_at: '2026-12-04T11:55:00Z' }, now).label, 'Running now')
  assert.equal(savedStatus({ status: 'completed', updated_at: '2026-10-20T10:22:28' }, now).label, '')
  assert.equal(savedStatus({ status: 'idle', mtime: now / 1000 }, now).savedAt.getTime(), now)
  assert.equal(savedStatus(null, now).live, false)
  // a finished manifest wins over a running status left in run_status.json (fitloop_1000_sonnet)
  const finished = { ...old, simulation_on_backend: true, manifest: { started_at: '2026-10-19T18:37:18', finished_at: '2026-10-20T10:22:28' } }
  assert.equal(savedStatus(finished, now).live, false)
  assert.equal(savedStatus(finished, now).poll, false)
})

test('a run still in progress keeps polling, and freshness reads the folder mtime as well as updated_at', () => {
  const now = Date.parse('2026-12-04T12:00:00Z')
  // started an hour ago, run_status.json not written yet (it is written when results are collected), files changing
  const going = { status: '', updated_at: '2026-12-04T11:00:00Z', mtime: (now - 60000) / 1000, manifest: { started_at: '2026-12-04T11:00:00Z' } }
  assert.deepEqual(
    (({ live, unfinished, poll, label }) => ({ live, unfinished, poll, label }))(savedStatus(going, now)),
    { live: true, unfinished: true, poll: true, label: 'Running now' }
  )
  // started long ago with a recent file change: still live, because the later of updated_at and mtime counts
  assert.equal(savedStatus({ status: 'running', updated_at: '2026-12-01T09:00:00Z', mtime: (now - 120000) / 1000 }, now).live, true)
  // no finish recorded and nothing changed for a day: not live, still polled, labelled not finished
  const quiet = { ...going, mtime: (now - 86400000) / 1000 }
  assert.deepEqual(
    (({ live, poll, label }) => ({ live, poll, label }))(savedStatus(quiet, now)),
    { live: false, poll: true, label: 'Not finished' }
  )
  // a run that recorded an error is not polled
  assert.equal(savedStatus({ ...quiet, manifest: { started_at: 'x', error: 'boom' } }, now).poll, false)
  // the date shown stays the run's own record, not the folder mtime
  assert.equal(savedStatus(going, now).savedAt.toISOString(), '2026-12-04T11:00:00.000Z')
})

test('an unfinished run polls fast only while its folder changed in the last two hours', () => {
  const now = Date.parse('2026-12-04T12:00:00Z')
  const manifest = { started_at: '2026-12-04T08:00:00Z' }
  // fresh: last change 90 minutes ago, not live (over 15 minutes) but still polled fast
  const fresh = savedStatus({ updated_at: '2026-12-04T08:00:00Z', mtime: (now - 90 * 60000) / 1000, manifest }, now)
  assert.deepEqual([fresh.live, fresh.poll, fresh.label], [false, true, 'Not finished'])
  // stale: a CLI killed without writing a finish; nothing changed for three hours, so slow polling only
  const stale = savedStatus({ updated_at: '2026-12-04T08:00:00Z', mtime: (now - 180 * 60000) / 1000, manifest }, now)
  assert.deepEqual([stale.live, stale.unfinished, stale.poll, stale.label], [false, true, false, 'Not finished'])
  // its simulation still on this backend keeps it polled however old the files are
  assert.equal(savedStatus({ updated_at: '2026-12-04T08:00:00Z', mtime: (now - 180 * 60000) / 1000, manifest, simulation_on_backend: true }, now).poll, true)
})

test('charts under a chat answer grow with their rows like the Results tab', () => {
  const mk = { by_segment: Array.from({ length: 30 }, (_, i) => ({ key: `S${i}` })), objections: [{}, {}], by_country: [{}], funnel: [['a', 1], ['b', 2]], pricing: { by_segment: Array(6).fill({}) } }
  assert.equal(answerChartHeight('segments', mk), 60 + 28 * 30)
  assert.equal(answerChartHeight('objections', mk), 220)
  assert.equal(answerChartHeight('by_country', mk), 240)
  assert.equal(answerChartHeight('funnel', mk), 240)
  assert.equal(answerChartHeight('pricing', mk), 60 + 28 * 12)
  assert.equal(answerChartHeight('intent', mk), 240)
  assert.equal(answerChartHeight('segments', null), 240)
})

test('a missing run and an unreachable server are different problems', () => {
  assert.equal(loadProblem('unknown run'), 'missing')
  assert.equal(loadProblem('Request failed (404)'), 'missing')
  assert.equal(loadProblem('Failed to fetch'), 'error')
  assert.equal(loadProblem(''), 'error')
})

test('the selected tab is written to the URL, Results is left out', () => {
  assert.deepEqual(queryForTab({ ask: '3' }, 'people'), { ask: '3', view: 'people' })
  assert.deepEqual(queryForTab({ view: 'people', ask: '3' }, 'results'), { ask: '3' })
  assert.deepEqual(queryForTab(undefined, 'feed'), { view: 'feed' })
})

test('every segment is charted and the chart grows with them', () => {
  const mk = { by_segment: Array.from({ length: 18 }, (_, i) => ({ key: `Segment ${i + 1}`, convert_yes: i, convert_maybe: 10, convert_no: 90 - i })) }
  assert.equal(segmentsOption(mk).yAxis.data.length, 18)
  assert.equal(barsHeight(18), 60 + 28 * 18)
  assert.equal(barsHeight(2), 260)
  assert.equal(barsHeight(3, { min: 220 }), 220)
})

test('people by country keep everyone: places past the top ten become one Other row', () => {
  const index = []
  for (let i = 0; i < 14; i++) for (let j = 0; j <= 14 - i; j++) index.push({ agent_id: `${i}-${j}`, country: `Country ${String(i).padStart(2, '0')}` })
  index.push({ agent_id: 'b', kind: 'community', country: 'Country 00' }, { agent_id: 'n' })
  const rows = peopleRows(index)
  assert.equal(rows.length, 11)
  assert.match(rows.at(-1)[0], /^Other \(\d+ countries\)$/)
  assert.equal(rows.reduce((n, [, v]) => n + v, 0), index.length - 1, 'every person counted, the community left out')
  assert.deepEqual(peopleRows([{ country: 'A' }, { country: 'B' }]).map(([k]) => k), ['A', 'B'])
  assert.equal(peopleOption(index).yAxis.data.length, 11)
  assert.equal(peopleOption([]), null)
})

test('purchase intent charts can share one y-axis top and never drop a scale label', () => {
  const a = { overall: { ssr: { purchase: { pmf: [0.1, 0.2, 0.37, 0.2, 0.13] } } } }
  const b = { overall: { ssr: { purchase: { pmf: [0.05, 0.1, 0.2, 0.25, 0.4] } } } }
  assert.equal(sharedIntentMax([a, b]), 40)
  assert.equal(sharedIntentMax([a, {}]), 40)
  assert.equal(sharedIntentMax([{}]), null)
  const option = intentOption(a, { max: 40 })
  assert.equal(option.yAxis.max, 40)
  assert.equal(option.xAxis.axisLabel.interval, 0)
  assert.equal(option.xAxis.axisLabel.overflow, 'break')
  assert.equal(intentOption(a).yAxis.max, undefined)
})

test('activity keeps people and accounts apart', () => {
  const agents = [{ agent_id: 1, agent_name: 'Ana' }, { agent_id: 2, agent_name: 'Fitloop' }, { agent_id: 3 }]
  const split = splitAgents(agents, [{ agent_id: 1, kind: 'persona' }, { agent_id: 2, kind: 'graph', name: 'Fitloop' }, { agent_id: 3, kind: 'community', name: 'Runners' }])
  assert.equal(split.known, true)
  assert.deepEqual(split.people.map((a) => a.agent_name), ['Ana'])
  assert.deepEqual(split.accounts.map((a) => [a.agent_name, a.kind]), [['Fitloop', 'graph'], ['Runners', 'community']])
  assert.deepEqual(splitAgents(agents, []).accounts.length, 3, 'a seed-only run: everyone is an account')
  assert.deepEqual(splitAgents(agents, null), { known: false, people: [], accounts: [], unknown: agents })
})

test('the round chart line counts actions per round, leaving "only read" out', () => {
  const byRound = actionsByRound([
    { round_num: 1, action_types: { CREATE_POST: 3, LIKE_POST: 2, DO_NOTHING: 9 } },
    { round_num: 2, action_types: { CREATE_COMMENT: 7, DO_NOTHING: 1 } }
  ])
  assert.deepEqual(roundTotals(byRound), { rounds: 2, actions: 12, busiest: { round: 2, total: 7 }, totals: [{ round: 1, total: 5 }, { round: 2, total: 7 }] })
  assert.deepEqual(roundTotals(actionsByRound([])), { rounds: 0, actions: 0, busiest: null, totals: [] })
})

test('the summary report counts agents apart from simulated people', () => {
  const seed = presentReport('summary.json', { agents: 14 })
  assert.deepEqual(seed.cards.map((c) => c.label), ['Agents in the social run'])
  const sim = presentReport('summary.json', { agents: 24, marketing: { people: 12, overall: { convert_no: 25 } } })
  assert.deepEqual(sim.cards.map((c) => c.label), ['Simulated people', 'Would not'])
})

test('the buyer survey step shows only for runs that have a survey or an intent chart (#604)', () => {
  const noSurvey = { has_survey: false }
  assert.equal(intentOption(noSurvey), null)
  assert.equal(showsIntentStep(noSurvey, intentOption(noSurvey)), false)
  assert.equal(showsIntentStep(undefined, null), false)

  const surveyed = { has_survey: true, overall: { ssr: { purchase: { pmf: [0.1, 0.2, 0.3, 0.25, 0.15] } } } }
  assert.equal(showsIntentStep(surveyed, intentOption(surveyed)), true)

  const converted = { overall: { convert_yes: 40, convert_maybe: 20, convert_no: 40 } }
  assert.equal(showsIntentStep(converted, intentOption(converted)), true)
})

test('the run page adds the buyer survey step through showsIntentStep (#604)', async () => {
  const { readFileSync } = await import('node:fs')
  const { fileURLToPath } = await import('node:url')
  const source = readFileSync(fileURLToPath(new URL('../../components/workspace/RunView.vue', import.meta.url)), 'utf8')
  assert.match(source, /if \(showsIntentStep\(mk\.value, intent\)\) out\.push\(\{ id: 'intent'/)
})
