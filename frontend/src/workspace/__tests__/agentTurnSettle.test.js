import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { newTurnState, reduceAgentEvent, settleTurn } from '../agentChat.js'

// Replays a turn's events through the reducer, then settles it the way runAgentTurn does.
function play(events, shown = '') {
  const state = newTurnState()
  let done = null
  for (const [name, data] of events) { reduceAgentEvent(state, name, data); if (name === 'done') done = data }
  return settleTurn(state, done, shown)
}

test('an approved ask that fails ends in an error with Retry, not a pending state', () => {
  const s = play([
    ['tool_start', { id: 'c1', tool: 'ask_buyers', label: 'Asking the simulated buyers', cost: 'spend' }],
    ['tool_result', { id: 'c1', tool: 'ask_buyers', status: 'failed', error: 'error: not set up yet (run: mm.sh setup)' }],
    ['done', { status: 'failed', message: "Couldn't reach the simulated buyers: error: not set up yet (run: mm.sh setup)" }]
  ])
  assert.equal(s.status, 'error')
  assert.equal(s.error.retry, true)
  assert.match(s.error.message, /^Couldn't reach the simulated buyers: /)
})

test('a turn that ends with nothing to show becomes an error', () => {
  const empty = play([['plan', { phase: 'review' }], ['done', { status: 'complete', message: '' }]])
  assert.equal(empty.status, 'error')
  assert.equal(empty.error.message, 'No answer came back for this message.')
  assert.equal(empty.error.retry, true)
  const failedTool = play([
    ['tool_start', { id: 'c1', tool: 'results', label: 'Reading the results' }],
    ['tool_result', { id: 'c1', tool: 'results', status: 'failed', error: 'no such run' }],
    ['done', { status: 'stopped', message: '' }]
  ])
  assert.equal(failedTool.status, 'error')
  assert.equal(failedTool.error.message, 'Reading the results failed: no such run')
  // a done that never arrived (null) is not an answer either
  assert.equal(settleTurn(newTurnState(), null).status, 'error')
})

test('answers, open approvals and server errors are left as they are', () => {
  assert.equal(play([['done', { status: 'complete', message: 'Here is the answer.' }]]).status, 'complete')
  const waiting = play([['approval_request', { id: 'ap_1', kind: 'spend', tool: 'ask_buyers' }], ['done', { status: 'waiting', message: '', pending: { id: 'ap_1' } }]])
  assert.equal(waiting.status, 'waiting')
  assert.equal(waiting.error, null)
  const shown = play([['done', { status: 'complete', message: '' }]], 'Text already on the message')
  assert.equal(shown.status, 'complete')
  const server = play([['error', { message: 'Your model could not answer.', actions: [{ id: 'open_model_settings', label: 'Open model settings' }] }]])
  assert.equal(server.status, 'error')
  assert.equal(server.error.retry, true)
  assert.equal(server.error.actions.length, 1)
})

test('the run of a turn always settles it, and the error box offers Retry', () => {
  const turn = readFileSync(new URL('../../components/workspace/agent/agentTurn.js', import.meta.url), 'utf8')
  const view = readFileSync(new URL('../../components/workspace/agent/AgentTurn.vue', import.meta.url), 'utf8')
  assert.match(turn, /settleTurn\(message\.agent, done, message\.content\)/)
  assert.match(turn, /retry: true/)
  assert.match(view, /emit\('retry'\)/)
})
