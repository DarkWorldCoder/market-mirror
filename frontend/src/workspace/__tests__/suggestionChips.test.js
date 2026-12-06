import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// Suggested follow-up chips must only show on the latest answer, like the next-step chips (#546).
const chat = readFileSync(fileURLToPath(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url)), 'utf8')

test('suggestion chips render only on the latest assistant answer', () => {
  const line = chat.match(/<div v-if="[^"]*m\.suggestions\?\.length[^"]*" class="direct-followups" role="group" aria-label="Suggested questions"/)?.[0] || ''
  assert.ok(line, 'the suggested questions group exists')
  assert.ok(/m\.id === lastMessageId/.test(line), `suggestions are gated on m.id === lastMessageId, got: ${line}`)
})
