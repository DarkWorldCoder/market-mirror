import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const read = (file) => readFileSync(fileURLToPath(new URL(`../../components/workspace/${file}`, import.meta.url)), 'utf8')

test('Show all buttons in a readable report expose their state and reset per report (#662, RE1)', () => {
  const source = read('ReadableReport.vue')
  const toggles = source.split('\n').filter((line) => line.includes('@click="toggle(i)"'))
  assert.equal(toggles.length, 2)
  for (const button of toggles) {
    assert.match(button, /:aria-expanded="Boolean\(expanded\[i\]\)"/)
    assert.match(button, /:aria-controls="sectionId\(i\)"/)
  }
  assert.match(source, /watch\(\(\) => props\.report,/, 'switching reports must collapse every section')
})

test('report categories are tabs, not pressed buttons styled as tabs (RE2)', () => {
  const source = read('ArtifactExplorer.vue')
  assert.match(source, /<TabsList variant="line" class="artifact-categories"/)
  assert.doesNotMatch(source, /workspace-modal-tabs/)
  assert.doesNotMatch(source, /<nav[^>]*artifact-categories/)
})

test('compare is a real table with row groups, without ARIA roles on divs (CO3)', () => {
  const source = read('CompareRuns.vue')
  assert.match(source, /<Table class="compare-table">/)
  assert.match(source, /<TableHead scope="rowgroup" colspan="3"/)
  assert.match(source, /<TableHead scope="row"/)
  assert.doesNotMatch(source, /role="(table|row|rowheader|cell|columnheader)"/)
  assert.doesNotMatch(source, /aria-level/)
})

test('compare will not offer the run already picked on the other side (#667, CO2)', () => {
  const source = read('CompareRuns.vue')
  assert.match(source, /:disabled="r\.name === picks\[side === 'a' \? 'b' : 'a'\]"/)
  assert.match(source, /Choose two different runs/)
})

test('the report explorer labels agents as people and accounts (RP6)', () => {
  assert.match(read('ResultTree.vue'), /agents: 'Agents \(people and accounts\)'/)
})

test('compare shows loading, error and empty only for what the list request returned (review of #956)', () => {
  const source = read('CompareRuns.vue')
  assert.match(source, /<LoadingSkeleton v-if="listState === 'loading'/)
  assert.match(source, /v-else-if="listState === 'error'[^"]*" class="compare-alert" role="alert"/)
  assert.match(source, /v-else-if="listState === 'empty'[^"]*" class="compare-fx-empty"/)
  assert.match(source, /listLoading: \{ type: Boolean/)
  assert.match(source, /listError: \{ type: String/)
})
