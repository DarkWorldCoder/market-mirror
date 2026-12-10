import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

test('the ask approval card shows who is asked, not the run total', () => {
  const src = readFileSync(new URL('../../components/workspace/agent/ApprovalCard.vue', import.meta.url), 'utf8')
  const tpl = src.split('<script')[0]
  // with a person: "Asking" with their name and segment; the People row is only for whole-panel steps
  assert.match(tpl, /<div v-if="card\.person"><dt>Asking<\/dt><dd>\{\{ card\.person\.name \|\| `Person \$\{card\.person\.agent_id\}` \}\}/)
  assert.match(tpl, /card\.person\.segment/)
  assert.match(tpl, /<div v-else><dt>People<\/dt>/)
  assert.match(tpl, /v-if="card\.question"/)
})
