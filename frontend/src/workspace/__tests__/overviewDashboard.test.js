import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import {
  decisionChartOption, decisionClass, decisionLabel, exportPlan, isLiveRun, isUnfinished, normalizedDecision, runsLine, unfinishedText
} from '../overviewInsights.js'

const colors = { text: '#111', muted: '#666', line: '#ddd', accent: '#a80', data: '#456', yes: '#080', maybe: '#a70', no: '#c00' }
const runs = [
  { name: 'a', decision: 'iterate', people: 28 },
  { name: 'b', decision: 'iterate', people: 1001 },
  { name: 'c', decision: 'no_go', people: 12 },
  { name: 'd', decision: null },
  { name: 'e', decision: '  GO ', people: 40 }
]

test('decisions read in one shape', () => {
  assert.equal(normalizedDecision('  GO '), 'go')
  assert.equal(normalizedDecision(''), 'unrecorded')
  assert.equal(decisionLabel('no_go'), 'No go')
  assert.equal(decisionLabel(undefined), 'No decision')
  assert.equal(decisionClass('go'), 'positive')
  assert.equal(decisionClass('no-go'), 'negative')
  assert.equal(decisionClass('iterate'), 'neutral')
  assert.equal(decisionClass(null), '')
})

test('the decision chart counts every run, runs without a decision included (OV1)', () => {
  const option = decisionChartOption(runs, colors)
  assert.deepEqual(option.yAxis.data, ['No go', 'No decision', 'Go', 'Iterate'])
  assert.deepEqual(option.series[0].data.map((d) => d.value), [1, 1, 1, 2])
  assert.deepEqual(option.series[0].data.map((d) => d.itemStyle.color), [colors.no, colors.data, colors.yes, colors.maybe])
  assert.equal(decisionChartOption([], colors).series[0].data.length, 0)
  assert.equal(decisionChartOption(runs, colors, { animate: false }).animation, false)
})

test('the overview imports every chart helper it calls (OV1 regression: palette was never imported)', () => {
  const source = readFileSync(fileURLToPath(new URL('../../components/workspace/WorkspaceOverview.vue', import.meta.url)), 'utf8')
  const script = source.slice(source.indexOf('<script setup>'), source.indexOf('</script>'))
  for (const name of ['palette', 'decisionChartOption']) {
    if (new RegExp(`\\b${name}\\(`).test(script)) {
      assert.match(script, new RegExp(`import \\{[^}]*\\b${name}\\b[^}]*\\} from`), `${name} is called but not imported`)
    }
  }
})

test('a saved running status reads as unfinished, never as live (OV5)', () => {
  assert.equal(isUnfinished({ status: 'running' }), true)
  assert.equal(isUnfinished({ status: 'completed' }), false)
  assert.equal(isUnfinished({}), false)
  assert.equal(unfinishedText({ status: 'pending' }), 'Last saved: pending')
  assert.equal(unfinishedText({}), '')
})

test('the overview running label uses the run card rule: live only when fresh or on the backend (OV5)', () => {
  const now = Date.parse('2026-12-04T12:00:00Z')
  const fresh = { status: 'running', updated_at: '2026-12-04T11:55:00Z' }
  const old = { status: 'in_progress', updated_at: '2026-12-03T11:55:00Z' }
  assert.equal(unfinishedText(fresh, now), 'Running now')
  assert.equal(isLiveRun(fresh, now), true)
  assert.equal(unfinishedText(old, now), 'Not running now')
  assert.equal(isLiveRun(old, now), false)
  assert.equal(unfinishedText({ ...old, simulation_on_backend: true }, now), 'Running now')
})

test('the export button says how many runs it writes and the file name shows a filter (#712)', () => {
  const all = exportPlan({ search: '', decision: '', day: '' }, 20, 20)
  assert.equal(all.filtered, false)
  assert.equal(all.label, 'Export all 20')
  assert.equal(all.filename, 'marketmirror-run-index.csv')
  const some = exportPlan({ search: 'Fitloop launch!', decision: 'no_go', day: '2026-10-18' }, 20, 3)
  assert.equal(some.filtered, true)
  assert.equal(some.label, 'Export 3 shown')
  assert.equal(some.filename, 'marketmirror-run-index-filtered-search-fitloop-launch-decision-no-go-day-2026-10-18.csv')
  assert.match(exportPlan({ decision: 'go' }, 20, 1).title, /^Download the 1 run shown by the filters/)
})

test('the reports page sums the runs in one line (OV10)', () => {
  assert.equal(runsLine(runs), '5 runs · 1,081 simulated people · 4 with a decision')
  assert.equal(runsLine([{ name: 'x' }]), '1 run · 0 with a decision')
  assert.equal(runsLine([]), '0 runs · 0 with a decision')
})

test('an empty run list is told apart only by real request results (review of #956)', async () => {
  const { runListState } = await import('../overviewInsights.js')
  assert.equal(runListState({ runs: [{ name: 'a' }] }), 'ready')
  assert.equal(runListState({ runs: [], loading: true }), 'loading')
  assert.equal(runListState({ runs: [], checking: true }), 'loading')
  assert.equal(runListState({ runs: [], error: 'Failed to fetch' }), 'error')
  assert.equal(runListState({ runs: [], checkError: 'Failed to fetch' }), 'error')
  assert.equal(runListState({ runs: [] }), 'empty')
  // the overview no longer reads the cross-run summary's count to decide that the list failed
  const source = readFileSync(fileURLToPath(new URL('../../components/workspace/WorkspaceOverview.vue', import.meta.url)), 'utf8')
  assert.doesNotMatch(source, /runsUnavailable = computed\([^\n]*total_runs/)
  assert.match(source, /const runsUnavailable = computed\(\(\) => listState\.value === 'error'\)/)
})

test('export writes the rows as shown, in the chosen sort', () => {
  const source = readFileSync(fileURLToPath(new URL('../../components/workspace/WorkspaceOverview.vue', import.meta.url)), 'utf8')
  const fn = source.slice(source.indexOf('function exportRuns()'), source.indexOf('</script>'))
  assert.match(fn, /const list = filteredRuns\.value/)
  assert.doesNotMatch(fn, /ordered\.value/)
})
