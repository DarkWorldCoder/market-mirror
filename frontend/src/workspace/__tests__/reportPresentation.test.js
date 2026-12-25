import test from 'node:test'
import assert from 'node:assert/strict'
import { reportInfo, preferredReport, tableRows, readableLabel, presentReport } from '../reportPresentation.js'
test('ordinary reports have readable names and source files remain addressable', () => {
 assert.equal(reportInfo('agent_stats.json').title, 'Persona activity')
 assert.equal(reportInfo('run_manifest.json').category, 'Advanced')
 assert.equal(reportInfo('future_custom_study.json').file, 'future_custom_study.json')
 assert.equal(reportInfo('future_custom_study.json').title, 'Future custom study')
})
test('the overview is opened before technical metadata or arbitrary file order', () => {
 assert.equal(preferredReport(['actions.json', 'run_manifest.json', 'summary.json']), 'summary.json')
 assert.equal(preferredReport(['run_manifest.json', 'survey.json']), 'survey.json')
 assert.equal(preferredReport([]), '')
})
test('saved funnel tuples become chart rows without changing zero or values', () => {
 assert.deepEqual(tableRows([['Aware', 40], ['Converted', 0]]), [{ label: 'Aware', count: 40 }, { label: 'Converted', count: 0 }])
 assert.equal(tableRows([['Bad', 'not numeric']]), null)
 assert.equal(readableLabel('mean_click_probability'), 'Mean click probability')
})
test('feed-test exposures are labelled per person and marked simulated, never called Views', () => {
 const report = presentReport('feed_test.json', { creatives: [{ id: 'a' }], personas_tested: 2999, exposures: 1,
   summary: { per_creative: { a: { expected_ctr: 2.5, impressions: 3000 } } } })
 const card = report.cards.find((c) => c.label === 'Exposures per person')
 assert.ok(card, 'the per-person value has a clear label')
 assert.equal(card.value, '1')
 assert.match(card.note, /simulated/i)
 assert.ok(!report.cards.some((c) => c.label === 'Views'), 'no card claims a total views count the data does not hold')
})

test('segment bars use the stated chance only when every segment has it, never a mix', () => {
 const summary = (segs) => ({ marketing: { overall: { convert_yes: 5 }, by_segment: segs } })
 const bars = (d) => presentReport('summary.json', d).sections.find((s) => s.type === 'bars' && /audience/.test(s.title))
 const mixed = bars(summary([
  { key: 'Parents', convert_yes: 2, expected_convert_yes: 13.3, n: 40 },
  { key: 'Students', convert_yes: 1.7, n: 30 }
]))
 assert.equal(mixed.title, 'Would buy, by audience')
 assert.deepEqual(mixed.rows.map((r) => r.value), [2, 1.7])
 const full = bars(summary([
  { key: 'Parents', convert_yes: 2, expected_convert_yes: 13.3, n: 40 },
  { key: 'Students', convert_yes: 1.7, expected_convert_yes: 4, n: 30 }
]))
 assert.equal(full.title, 'Chance of buying they stated, by audience')
 assert.deepEqual(full.rows.map((r) => r.value), [13.3, 4])
})
test('persona activity counts only personas as people when the run index is given', () => {
 const stats = [
  { agent_id: 1, agent_name: 'Ana', total_actions: 3 },
  { agent_id: 2, agent_name: 'Ben', total_actions: 2 },
  { agent_id: 3, agent_name: 'Fitloop', total_actions: 9 },
  { agent_id: 4, agent_name: 'r/budgetfitness', total_actions: 5 }
 ]
 const index = [
  { agent_id: 1, kind: 'persona' }, { agent_id: 2, kind: 'persona' },
  { agent_id: 3, kind: 'graph' }, { agent_id: 4, kind: 'community' }
 ]
 const r = presentReport('agent_stats.json', stats, index)
 assert.equal(r.cards[0].value, '2')
 assert.equal(r.cards[0].label, 'Simulated people')
 const tags = r.sections[0].rows.map((x) => x.note)
 assert.ok(tags.some((n) => /Brand account/.test(n)) && tags.some((n) => /Community account/.test(n)))
 // an agent the index does not list is not a persona, so it is an account
 const extra = presentReport('agent_stats.json', [...stats, { agent_id: 9, agent_name: 'Unlisted', total_actions: 1 }], index)
 assert.equal(extra.cards[0].value, '2')
 assert.equal(extra.cards[1].value, '3')
})

test('missing bar values stay null and sort last, while real zeros remain 0 (#656)', () => {
 const summary = presentReport('summary.json', {
  marketing: {
   by_segment: [
    { key: 'Missing', convert_yes: null },
    { key: 'Zero', convert_yes: 0 },
    { key: 'Active', convert_yes: 25 }
   ],
   objections: [
    { label: 'No share recorded' },
    { label: 'Zero share', share: 0 },
    { label: 'Price', share: 42 }
   ]
  }
 })
 const segRows = summary.sections.find((s) => s.title === 'Would buy, by audience').rows
 assert.deepEqual(segRows.map((r) => [r.label, r.value]), [['Active', 25], ['Zero', 0], ['Missing', null]])
 const objRows = summary.sections.find((s) => s.title === 'Why people said no').rows
 assert.deepEqual(objRows.map((r) => [r.label, r.value]), [['Zero share', 0], ['Price', 42], ['No share recorded', null]])

 const analysts = presentReport('analyst_panel.json', {
  analysts: [{ id: 'A', lens: 'Marketer', result: { headline: 'Ok' } }],
  consensus: { themes: [{ theme: 'Unscored' }, { theme: 'None', share: 0 }, { theme: 'Trust', share: 60 }] }
 })
 assert.deepEqual(
  analysts.sections.find((s) => s.title === 'Themes they raised').rows.map((r) => [r.label, r.value]),
  [['None', 0], ['Trust', 60], ['Unscored', null]]
 )

 const market = presentReport('market_report.json', {
  sections: { objections: [{ objection: 'Missing' }, { objection: 'Zero', share_pct: 0 }, { objection: 'Cost', share_pct: 35 }] }
 })
 assert.deepEqual(
  market.sections.find((s) => s.title === 'Top objections').rows.map((r) => [r.label, r.value]),
  [['Zero', 0], ['Cost', 35], ['Missing', null]]
 )

 const pitch = presentReport('pitch.json', {
  objections: [{ type: 'missing' }, { type: 'zero', share: 0 }, { type: 'price', share: 50 }],
  by_segment: [{ segment: 'Unknown' }, { segment: 'Zero', yes: 0 }, { segment: 'Founders', yes: 30 }]
 })
 assert.deepEqual(
  pitch.sections.find((s) => s.title === 'Objections raised').rows.map((r) => [r.label, r.value]),
  [['Zero', 0], ['Price', 50], ['Missing', null]]
 )
 assert.deepEqual(
  pitch.sections.find((s) => s.title === 'Said yes, by audience').rows.map((r) => [r.label, r.value]),
  [['Zero', 0], ['Founders', 30], ['Unknown', null]]
 )
})
