import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const source = readFileSync(
  fileURLToPath(new URL('../../components/workspace/agent/ToolCard.vue', import.meta.url)),
  'utf8'
)

test('the tool log is not a live region, so polling does not re-announce it (#560)', () => {
  const logPre = source.match(/<pre class="agent-tool-log"[^>]*>/)
  assert.ok(logPre, 'the tool log <pre> should exist')
  assert.doesNotMatch(logPre[0], /aria-live/)
})
