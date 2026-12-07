import test from 'node:test'
import assert from 'node:assert/strict'
import { autoMode, latestContext, modeFor, scopeFor, setToolChoice, toolChoice, toolOverrides, toolsLabel, usedDetail, usedSummary, withPlan } from '../routing.js'

test('Auto picks Solo unless the request asks for several analysts', () => {
  assert.equal(autoMode('show results'), 'standard')
  assert.equal(autoMode('what should i test next'), 'standard')
  assert.equal(autoMode('get a team review of this pricing plan'), 'team')
  assert.equal(autoMode('I want several analysts to look at the launch'), 'team')
  assert.equal(modeFor('auto', 'have the team check it'), 'team')
  assert.equal(modeFor('standard', 'team review please'), 'standard')
  assert.equal(modeFor('note', 'hello'), 'note')
})

test('the newest context state travels with the conversation', () => {
  const messages = [{ role: 'assistant', content: 'a', context_state: { run: 'a' } }, { role: 'user', content: 'b' },
    { role: 'assistant', content: 'c', context_state: { run: 'c' } }, { role: 'user', content: 'continue' }]
  assert.deepEqual(latestContext(messages), { run: 'c' })
  assert.equal(latestContext([{ role: 'user', content: 'x' }]), null)
  assert.deepEqual(withPlan({ run: 'c', plan: { id: null, goal: 'g' } }, { id: 'apl_1' }).plan, { id: 'apl_1', goal: 'g' })
})

test('tool overrides: pin, block and back to Auto', () => {
  let v = setToolChoice(null, 'research', 'pin')
  assert.equal(toolChoice(v, 'research'), 'pin')
  v = setToolChoice(v, 'research', 'block')
  assert.deepEqual(v, { pin: [], block: ['research'] })
  assert.equal(toolsLabel(v), 'Custom')
  v = setToolChoice(v, 'research', 'auto')
  assert.equal(toolsLabel(v), 'Auto')
  assert.deepEqual(toolOverrides({ pin: ['a', 'a'], block: ['a', 'b'] }), { pin: ['a'], block: ['b'] })
})

test('the Used line names each tool once; details carry why and cost', () => {
  const used = [{ tool: 'open_view', title: 'Results', why: 'free read', cost: 'free' },
    { tool: 'open_view', title: 'Objections by country', why: 'free read', cost: 'free' },
    { tool: 'open_view', title: 'Results', why: 'again', cost: 'free' }]
  assert.equal(usedSummary(used), 'Used: Results, Objections by country')
  assert.equal(usedSummary([]), '')
  assert.equal(usedDetail({ why: 'picked by the model', cost: '12 model calls' }), 'picked by the model · 12 model calls')
})

test('scope: a chosen run, the workspace, or Auto', () => {
  assert.equal(scopeFor('fitloop_v2', 'auto'), 'run')
  assert.equal(scopeFor('', 'workspace'), 'workspace')
  assert.equal(scopeFor('', 'auto'), 'auto')
})
