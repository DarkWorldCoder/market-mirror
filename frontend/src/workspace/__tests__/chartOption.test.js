import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { applyChartOption } from '../chartOption.js'

const fakeChart = () => {
  const calls = []
  return { calls, setOption: (...args) => calls.push(['setOption', ...args]), clear: () => calls.push(['clear']) }
}

test('a null option clears the canvas and an option draws it again (#624)', () => {
  const chart = fakeChart()
  const option = { series: [{ type: 'bar', data: [1] }] }
  assert.equal(applyChartOption(chart, option), true)
  assert.equal(applyChartOption(chart, null), false)
  assert.equal(applyChartOption(chart, option), true)
  assert.deepEqual(chart.calls, [['setOption', option, true], ['clear'], ['setOption', option, true]])
})

test('without a chart instance there is nothing to clear or draw', () => {
  assert.equal(applyChartOption(null, { series: [] }), false)
  assert.equal(applyChartOption(null, null), false)
})

test('EChart.vue applies its option through applyChartOption even when the option is null (#624)', () => {
  const source = readFileSync(fileURLToPath(new URL('../../components/workspace/EChart.vue', import.meta.url)), 'utf8')
  assert.match(source, /applyChartOption\(chart, props\.option && motionOption\(/)
  assert.doesNotMatch(source, /if \(!el\.value \|\| !props\.option\) return/)
})
