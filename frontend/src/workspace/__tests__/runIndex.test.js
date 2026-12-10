import test from 'node:test'
import assert from 'node:assert/strict'
import { cardSummary, chartHeight, headlineTiles, objectionText, seriesColor, shareText, specOption, specTable, summaryDecision, validSpec, valueText, verdictLabel } from '../runIndex.js'

const p = { text: '#111', muted: '#666', line: '#ddd', data: '#444', yes: 'Y', maybe: 'M', no: 'N', series: ['a', 'b', 'c'] }

test('validSpec keeps known chart types and trims series to the categories', () => {
  assert.equal(validSpec(null), null)
  assert.equal(validSpec({ type: 'pie', x: ['a'], series: [{ data: [1] }] }), null)
  assert.equal(validSpec({ type: 'bar', x: [], series: [{ data: [1] }] }), null)
  const s = validSpec({ type: 'bar', x: ['a', 'b'], series: [{ name: 'n', data: [1, 'x', 3] }], unit: '%', margins: [[0, 2], [1, 3]] })
  assert.deepEqual(s.series[0].data, [1, 0])
  assert.equal(s.unit, '%')
  assert.deepEqual(s.margins, [[0, 2], [1, 3]])
  assert.equal(validSpec({ type: 'bar', x: ['a'], series: [{ data: [1] }], margins: [[0, 1], [2, 3]] }).margins, null)
})

test('verdict and sentiment keys keep their colours', () => {
  assert.equal(seriesColor('yes', 0, p), 'Y')
  assert.equal(seriesColor('neg', 2, p), 'N')
  assert.equal(seriesColor('maybe', 1, p), 'M')
  assert.equal(seriesColor('India', 4, p), 'b')
})

test('stacked bars run to 100% and reverse categories for top-down reading', () => {
  const opt = specOption({ type: 'stacked_bar', x: ['Kenya', 'India'], unit: '%', series: [{ name: 'Yes', key: 'yes', data: [10, 20] }, { name: 'No', key: 'no', data: [90, 80] }] }, p)
  assert.equal(opt.xAxis.max, 100)
  assert.deepEqual(opt.yAxis.data, ['India', 'Kenya'])
  assert.equal(opt.series[0].stack, 'all')
  assert.equal(opt.series[0].itemStyle.color, 'Y')
  assert.deepEqual(opt.series[1].data, [80, 90])
})

test('line and funnel options', () => {
  const line = specOption({ type: 'line', x: ['0', '1'], series: [{ name: 'Positive', key: 'pos', data: [1, 2] }] }, p)
  assert.equal(line.series[0].type, 'line')
  assert.equal(line.series[0].itemStyle.color, 'Y')
  const funnel = specOption({ type: 'funnel', x: ['Clicked', 'Converted'], series: [{ name: 'People', data: [20, 5] }] }, p)
  assert.deepEqual(funnel.series[0].data, [5, 20])
  assert.equal(funnel.series[0].label.formatter({ value: 5 }), '5 · 25%')
})

test('tooltips carry the margins of a single series', () => {
  const opt = specOption({ type: 'bar', x: ['Yes', 'No'], unit: '%', series: [{ name: 'Share', data: [10, 90] }], margins: [[8, 12], [88, 92]] }, p)
  const text = opt.tooltip.formatter([{ dataIndex: 1, marker: '', seriesName: 'Share', value: 10 }])
  assert.match(text, /Yes/)
  assert.match(text, /10% \(8–12\)/)
})

test('value, share and table text', () => {
  assert.equal(valueText(12.345, '%'), '12.3%')
  assert.equal(valueText(1204), '1,204')
  assert.equal(valueText(null), '–')
  assert.equal(shareText({ pct: 0.7, low: 0.5, high: 1.1 }), '0.7% (0.5–1.1)')
  const t = specTable({ type: 'bar', x: ['a'], x_label: 'Segment', unit: '%', series: [{ name: 'Share', data: [5] }], margins: [[1, 9]] })
  assert.deepEqual(t, { head: ['Segment', 'Share'], rows: [['a', '5% (1–9)']] })
  assert.ok(chartHeight({ type: 'bar', x: ['a', 'b', 'c'], series: [{ data: [1, 2, 3] }] }) >= 180)
})

test('decision, tiles and card summaries', () => {
  assert.equal(summaryDecision({ decision: null }), null)
  assert.deepEqual(summaryDecision({ decision: { decision: 'iterate', summary: 'Fix it' }, decision_derived: true, decision_basis: 'b' }),
    { decision: 'iterate', derived: true, summary: 'Fix it', basis: 'b', confidence: '' })
  assert.equal(verdictLabel('no-go'), 'No-go')
  assert.equal(verdictLabel('iterate'), 'Iterate')
  assert.deepEqual(headlineTiles({ headline: [{ key: 'people', label: 'People', value: 0 }, { key: 'posts', label: 'Posts', value: 0 }, { key: 'feed', label: 'Feed', value: 5140 }] }).map((t) => t.value), ['0', '5,140'])
  assert.equal(cardSummary({ data: { hits: [1, 2], matched: 729 } }), '729 matching sayings')
  assert.equal(cardSummary({ view: 'compare', data: { gap: { reading: 'Within the noise.' } } }), 'Within the noise.')
})

test('objection counts keep the survey share apart from the pitch and landing page', () => {
  assert.equal(objectionText({ share: 21.3, low: 19.9, high: 22.8, pitch: 1328, landing: 4 }), '21.3% (19.9–22.8) of survey answers · 1,328 in the pitch · 4 on the landing page')
  assert.equal(objectionText({ share: null, people: 12 }), '12 people')
  assert.equal(objectionText(null), '')
})
