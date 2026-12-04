import test from 'node:test'
import assert from 'node:assert/strict'
import { decisionKey, decisionMix, experimentsOverview, sortRows } from '../experimentsOverview.js'
import { normalizeInsights } from '../overviewInsights.js'

const insights = normalizeInsights({
  total_runs: 3,
  runs: [
    { name: 'b', title: 'Beta', date: '2026-11-20', decision: 'go', people: 300 },
    { name: 'a', title: 'Alpha', date: '2026-11-25', decision: 'no_go', people: 30 },
    { name: 'c', title: 'Gamma', date: '2026-10-02', decision: 'unrecorded', people: null }
  ],
  intent: [{ run: 'b', rate: 41.2, n: 300 }, { run: 'a', rate: 12, n: 30 }],
  spend: { runs: [{ run: 'b', spent_usd: 1.25 }], total_usd: 1.25 },
  trust: { runs: [{ run: 'b', grade: 'B', calibrated: true, n_real: 80 }, { run: 'a', grade: 'D', calibrated: false }] }
})

test('stat row adds up runs, people, verdicts, spend and real checks', () => {
  const { stats, rows } = experimentsOverview(insights, [{ name: 'd', title: 'Delta', decision: 'Iterate', people: 12 }])
  assert.deepEqual(stats, { runs: 4, people: 342, go: 1, iterate: 1, no_go: 1, unrecorded: 1, spend_usd: 1.25, checked: 1 })
  const b = rows.find((r) => r.name === 'b')
  assert.deepEqual(b, { name: 'b', title: 'Beta', date: '2026-11-20', people: 300, decision: 'go', rate: 41.2, n: 300, spend: 1.25, grade: 'B', checked: true, n_real: 80 })
  assert.equal(rows.find((r) => r.name === 'd').decision, 'iterate')
  assert.equal(decisionMix(stats), '1 go · 1 iterate · 1 no-go')
})

test('empty and broken payloads give an empty overview, not an error', () => {
  const { stats, rows } = experimentsOverview(normalizeInsights(null), [])
  assert.equal(stats.runs, 0)
  assert.equal(stats.spend_usd, 0)
  assert.deepEqual(rows, [])
  assert.equal(decisionMix(stats), 'No verdicts saved')
  assert.equal(experimentsOverview(undefined).rows.length, 0)
})

test('sorting: newest first by default, missing values last in both directions', () => {
  const { rows } = experimentsOverview(insights)
  assert.deepEqual(sortRows(rows).map((r) => r.name), ['a', 'b', 'c'])
  assert.deepEqual(sortRows(rows, 'title').map((r) => r.name), ['a', 'b', 'c'])
  assert.deepEqual(sortRows(rows, 'rate').map((r) => r.name), ['b', 'a', 'c'])
  assert.deepEqual(sortRows(rows, 'rate', 'asc').map((r) => r.name), ['a', 'b', 'c'])
  assert.deepEqual(sortRows(rows, 'spend', 'asc').map((r) => r.name), ['b', 'a', 'c'])
  assert.deepEqual(sortRows(rows, 'decision').map((r) => r.name), ['b', 'a', 'c'])
  assert.deepEqual(sortRows(rows, 'checked').map((r) => r.name), ['b', 'a', 'c'])
  assert.deepEqual(sortRows(rows, 'nonsense').map((r) => r.name), ['a', 'b', 'c'])
})

test('decision words map like the backend', () => {
  assert.equal(decisionKey('Launch'), 'go')
  assert.equal(decisionKey('no-go'), 'no_go')
  assert.equal(decisionKey('refine'), 'iterate')
  assert.equal(decisionKey(''), 'unrecorded')
})
