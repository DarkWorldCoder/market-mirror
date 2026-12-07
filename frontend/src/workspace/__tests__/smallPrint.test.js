import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = (f) => readFileSync(new URL(`../../components/workspace/${f}`, import.meta.url), 'utf8')

test('method notes sit behind one (i) per section instead of printing as small print', () => {
  for (const f of ['overview/IntentPanel.vue', 'overview/ObjectionsPanel.vue', 'overview/AudiencesPanel.vue', 'overview/SpendPanel.vue', 'CompareRuns.vue', 'RunActivity.vue', 'LandingAnalysis.vue', 'BrainResponseSection.vue']) {
    const src = read(f)
    assert.match(src, /<InfoHint\b/, `${f} has an (i) button`)
    assert.doesNotMatch(src, /class="(ovi|la|ra|compare|sf)-note"[^>]*>(Simulated answers|Counts are simulated|Bars show|"Only read"|Ordered by)/, `${f} still prints a method note`)
  }
  assert.doesNotMatch(read('WorkspaceOverview.vue'), /These conclusions come from simulated participants|Participant counts represent simulated people/)
  assert.doesNotMatch(read('PeopleExplorer.vue'), /class="pe-note pe-foot"/)
})
