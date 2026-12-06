import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { activitySteps, pendingStatus, toolShowsProgress } from '../pendingStatus.js'

test('a plain request says what it is doing now', () => {
  assert.equal(pendingStatus({}), 'Asking the model…')
  assert.equal(pendingStatus({ run: 'fitloop' }), 'Reading your runs…')
  assert.equal(pendingStatus({ mode: 'note' }), 'Sharing your note…')
  assert.equal(pendingStatus({ mode: 'team' }), 'Asking the reviewers…')
  const events = [{ type: 'tool', tool: 'browse_page', status: 'working', label: 'Opening the website' }]
  assert.equal(pendingStatus({ events }), 'Opening the website…')
  events.push({ type: 'tool', tool: 'browse_page', status: 'completed', label: 'Opened the website' })
  assert.equal(pendingStatus({ events }), 'Writing the answer…')
})

test('an agent turn: model, tool, approval, then writing', () => {
  const turn = { cards: [], status: 'working', pending: null }
  assert.equal(pendingStatus({ turn }), 'Asking the model…')
  assert.equal(pendingStatus({ turn, run: 'x' }), 'Reading your runs…')
  turn.cards.push({ type: 'tool', id: 1, label: 'Opening the view', status: 'running' })
  assert.equal(pendingStatus({ turn }), 'Opening the view…')
  assert.equal(toolShowsProgress(turn), true)
  turn.cards[0].status = 'completed'
  assert.equal(toolShowsProgress(turn), false)
  assert.equal(pendingStatus({ turn }), 'Writing the answer…')
  turn.pending = { id: 'p1' }
  turn.cards.push({ type: 'approval', card: { id: 'p1' }, answered: null })
  assert.equal(pendingStatus({ turn }), 'Waiting for approval…')
})

test('steps fold repeated events into one row each', () => {
  const steps = activitySteps([{ type: 'tool', id: 'a', status: 'working' }, { type: 'tool', id: 'a', status: 'completed' }, { type: 'agent', id: 'r1', status: 'working' }, null])
  assert.deepEqual(steps.map((s) => s.status), ['completed', 'working'])
})

test('the chat shows one pending state: no skeleton bars, no bordered activity box', () => {
  const chat = readFileSync(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url), 'utf8')
  const turn = readFileSync(new URL('../../components/workspace/agent/AgentTurn.vue', import.meta.url), 'utf8')
  const pending = readFileSync(new URL('../../components/workspace/chat/PendingAnswer.vue', import.meta.url), 'utf8')
  assert.doesNotMatch(chat, /<RequestActivity/)
  assert.doesNotMatch(turn, /LoadingSkeleton/)
  assert.match(chat, /v-if="busy && !agentAnswering"/)
  assert.match(pending, /role="status" aria-live="polite"/)
  assert.match(pending, /prefers-reduced-motion: reduce/)
})
