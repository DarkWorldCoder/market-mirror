import assert from 'node:assert/strict'
import test from 'node:test'
import { agentBody, agentReply, interruptAgentReply, messageForSave, recoverAgentReply, runAgentTurn } from '../../components/workspace/agent/agentTurn.js'

test('saving a recovered view preserves the shared stream, but local stops stay interrupted', () => {
  const reply = agentReply('reply')
  reply.agent.cards.push({ type: 'tool', status: 'running' })
  const original = structuredClone(reply)
  recoverAgentReply(reply)
  assert.equal(reply.agent.status, 'error')
  assert.equal(reply.agent.cards[0].status, 'interrupted')
  assert.deepEqual(messageForSave(reply), original)
  const local = agentReply('reply')
  interruptAgentReply(local)
  assert.equal(messageForSave(local).agent.status, 'error')
})

test('retry sends the saved question files, not attachments from a different turn or an approval', () => {
  const userMessage = { role: 'user', content: 'Summarize', attachedFiles: [{ name: 'memo.txt', text: 'memo' }] }
  const messages = [userMessage, agentReply('reply')]
  assert.deepEqual(agentBody({ messages, userMessage }).files, userMessage.attachedFiles)
  assert.equal(agentBody({ messages, userMessage: { role: 'user' } }).files, undefined)
  assert.equal(agentBody({ messages, userMessage, resume: { id: 'approval' } }).files, undefined)
})

test('a saved working reply becomes retryable without losing tool results or claiming cancellation', () => {
  const reply = agentReply('reply')
  reply.agent.cards.push({ type: 'tool', status: 'completed', preview: 'result' },
    { type: 'tool', status: 'running', job_id: 'job' })
  const saved = JSON.parse(JSON.stringify(reply))
  assert.equal(interruptAgentReply(saved), true)
  assert.equal(saved.agent.status, 'error')
  assert.match(saved.agent.error.message, /interrupted/)
  assert.deepEqual(saved.agent.cards[0], reply.agent.cards[0])
  assert.deepEqual(saved.agent.cards[1], { type: 'tool', status: 'interrupted', job_id: 'job' })
  assert.equal(interruptAgentReply(saved), false)
  assert.equal(reply.agent.status, 'working')
})

test('recovery leaves approvals, terminal responses and ordinary messages alone', () => {
  const messages = [{ role: 'user' }, { role: 'assistant', content: 'plain' },
    ...['waiting', 'complete', 'error'].map(status => ({ role: 'assistant', agent: { status, pending: { id: 'a' } } }))]
  const original = structuredClone(messages)
  messages.forEach(interruptAgentReply)
  assert.deepEqual(messages, original)
})

for (const detail of ['Failed to fetch', 'NetworkError when attempting to fetch resource.']) {
  test(`an agent turn explains a dropped connection: ${detail}`, async (t) => {
    t.mock.method(globalThis, 'fetch', async () => { throw new TypeError(detail) })
    const message = agentReply('reply')
    message.agent.cards.push({ type: 'tool', status: 'running', job_id: 'job' })

    assert.equal(await runAgentTurn({ message, body: {} }), null)
    assert.equal(message.agent.status, 'error')
    assert.equal(message.agent.error.message, 'The connection was interrupted. Try again.')
    assert.equal(message.agent.cards[0].status, 'interrupted')
  })
}

test('a late done frame cannot replace the interruption saved on a chat switch', async (t) => {
  const controller = new AbortController()
  const message = agentReply('reply')
  const frames = 'event: plan\ndata: {"phase":"setup"}\n\nevent: done\ndata: {"message":"late"}\n\n'
  t.mock.method(globalThis, 'fetch', async url => url.endsWith('/session')
    ? Response.json({ success: true, data: { token: 'test' } })
    : new Response(frames))
  const result = await runAgentTurn({ message, body: {}, signal: controller.signal, onChange() {
    if (!controller.signal.aborted) {
      interruptAgentReply(message)
      controller.abort()
    }
  } })
  assert.equal(message.agent.phase, 'setup')
  assert.equal(message.agent.status, 'error')
  assert.equal(result, null)
  assert.equal(message.content, '')
  assert.match(message.agent.error.message, /interrupted/)
})
