import test from 'node:test'
import assert from 'node:assert/strict'
import {
  approvePlan, autopilotOn, liftCap, capError, changePlan, changeSteps, createPlan, defaultCap, editableSteps, getPlan,
  inputCard, isEnded, listPlans, mergePoll, meter, money, pauseOptions, planIntro, planTotals, pollDelay, resumePlan,
  setAutopilot, statusLabel, stepCost, stepLabel, stepLine, stopPlan, submitInputs, pausePlan
} from '../autopilot.js'

function recorder(reply = {}) {
  const calls = []
  const request = async (url, options = {}) => { calls.push({ url, ...options }); return typeof reply === 'function' ? reply(url) : reply }
  return { calls, request }
}

function memory() {
  const data = {}
  return { getItem: (k) => (k in data ? data[k] : null), setItem: (k, v) => { data[k] = String(v) }, data }
}

const PLAN = {
  id: 'apl_0123456789abcdef0123', status: 'awaiting_approval', revision: 3,
  estimate: { usd: 0.86, calls: 86, complete: true },
  steps: [
    { id: 's1', tool: 'doctor', phase: 'setup', label: 'Checking MarketMirror', cost: 'free', status: 'waiting', outside_notes: [], estimate: { calls: 0, usd: 0 } },
    { id: 's2', tool: 'market_test', phase: 'test', label: 'Market test', cost: 'spend', status: 'waiting', outside_notes: [], estimate: { calls: 86, usd: 0.86, people: 30 }, args: { config: { name: 'ap', auto_personas: 30 } } },
    { id: 's3', tool: 'research', phase: 'setup', label: 'Reading what real people say', cost: 'outside', status: 'done', outside_notes: ['contacts public websites'], estimate: { calls: 0, usd: 0 } }
  ],
  inputs: [{ name: 'input.ad_a', label: 'Ad a', type: 'textarea', required: true, filled: false },
    { name: 's2:config.requirement', label: 'Question', type: 'textarea', required: true, filled: true }]
}

test('the client calls the plan endpoints with the right bodies', async () => {
  const { calls, request } = recorder({ id: 'x' })
  await createPlan({ sessionId: 'chat-12345678', goal: 'Test two ads', model: 'm_abc', run: '' }, request)
  await getPlan(PLAN.id, 4, request)
  await submitInputs(PLAN.id, { 'input.ad_a': 'Hi' }, request)
  await approvePlan(PLAN.id, { revision: 3, capUsd: '1.08', allowOutside: 0 }, request)
  await pausePlan(PLAN.id, request)
  await resumePlan(PLAN.id, { decision: 'raise_cap', capUsd: '2' }, request)
  await resumePlan(PLAN.id, {}, request)
  await stopPlan(PLAN.id, request)
  await changePlan(PLAN.id, { revision: 5, steps: [] }, request)
  assert.deepEqual(calls.map((c) => [c.method || 'GET', c.url.replace(PLAN.id, 'ID')]), [
    ['POST', '/api/workspace/autopilot/plans'], ['GET', '/api/workspace/autopilot/plans/ID?since=4'],
    ['POST', '/api/workspace/autopilot/plans/ID/inputs'], ['POST', '/api/workspace/autopilot/plans/ID/approve'],
    ['POST', '/api/workspace/autopilot/plans/ID/pause'], ['POST', '/api/workspace/autopilot/plans/ID/resume'],
    ['POST', '/api/workspace/autopilot/plans/ID/resume'], ['POST', '/api/workspace/autopilot/plans/ID/stop'],
    ['POST', '/api/workspace/autopilot/plans/ID/change']])
  assert.deepEqual(calls[0].body, { session_id: 'chat-12345678', goal: 'Test two ads', model: 'm_abc' })
  assert.deepEqual(calls[3].body, { revision: 3, cap_usd: 1.08, allow_outside: false })
  assert.deepEqual(calls[5].body, { decision: 'raise_cap', cap_usd: 2 })
  assert.deepEqual(calls[6].body, { decision: 'resume' })
})

test('listing plans returns the array, and an unchanged poll keeps the shown plan', async () => {
  const { request } = recorder({ plans: [{ id: 'a' }] })
  assert.deepEqual(await listPlans('chat-12345678', request), [{ id: 'a' }])
  assert.equal(mergePoll(PLAN, { changed: false, revision: 3 }), PLAN)
  const next = { ...PLAN, revision: 4 }
  assert.equal(mergePoll(PLAN, next), next)
})

test('the toggle is off by default and remembered per chat', () => {
  const store = memory()
  assert.equal(autopilotOn('chat-a', store), false)
  setAutopilot('chat-a', true, store)
  assert.equal(autopilotOn('chat-a', store), true)
  assert.equal(autopilotOn('chat-b', store), false)
  setAutopilot('chat-a', false, store)
  assert.equal(autopilotOn('chat-a', store), false)
  assert.equal(autopilotOn('', store), false)
  store.setItem('mm-autopilot', 'not json')
  assert.equal(autopilotOn('chat-a', store), false)
  const broken = { getItem() { throw new Error('blocked') }, setItem() { throw new Error('blocked') } }
  assert.doesNotThrow(() => setAutopilot('chat-a', true, broken))
  assert.equal(autopilotOn('chat-a', broken), false)
})

test('money, default cap and the cap check', () => {
  assert.equal(money(0.86), '$0.86')
  assert.equal(money(0.004), '<$0.01')
  assert.equal(money(null), 'unknown')
  assert.equal(defaultCap(0.86), 1.08)
  assert.equal(defaultCap(0.8), 1)
  assert.equal(defaultCap(0), 0)
  assert.equal(capError('1.08'), '')
  assert.match(capError(''), /Enter a spending cap/)
  assert.match(capError('-1'), /\$0 or more/)
  assert.match(capError('5000'), /\$1000 or less/)
  assert.match(capError('0', { hasSpend: true }), /above \$0/)
  assert.equal(capError('0', { hasSpend: false }), '')
  assert.match(capError('0.5', { spent: 0.6 }), /already spent/)
  assert.match(capError('1', { above: 1 }), /more than the current \$1.00 cap/)
})

test('the spend meter clamps and warns near the cap', () => {
  assert.deepEqual(meter(0.5, 1), { pct: 50, tone: 'ok', label: '$0.50 of $1.00 cap', value: 0.5, max: 1 })
  assert.equal(meter(0.85, 1).tone, 'near')
  const full = meter(1.4, 1)
  assert.equal(full.pct, 100)
  assert.equal(full.tone, 'full')
  assert.equal(full.value, 1)
  assert.equal(meter(0.2, null).label, '$0.20 spent')
})

test('labels, polling and pause options', () => {
  assert.equal(stepLabel('skipped'), 'Skipped')
  assert.equal(statusLabel('awaiting_approval'), 'Waiting for your approval')
  assert.equal(pollDelay({ status: 'running' }), 2000)
  assert.equal(pollDelay({ status: 'running' }, 3), 16000)
  assert.equal(pollDelay({ status: 'running' }, 10), 30000)
  assert.equal(pollDelay({ status: 'paused' }), 6000)
  assert.equal(pollDelay({ status: 'done' }), null)
  assert.equal(pollDelay({ status: 'awaiting_approval' }), null)
  assert.equal(isEnded({ status: 'stopped' }), true)
  assert.deepEqual(pauseOptions({ options: ['raise_cap', 'skip', 'stop'] }).map((o) => [o.label, o.primary, o.needsCap]),
    [['Raise the cap', true, true], ['Skip this step', false, false], ['Stop', false, false]])
  assert.deepEqual(pauseOptions(null), [])
})

test('plan totals, step costs and the intro line count only steps still to run', () => {
  const t = planTotals(PLAN)
  assert.deepEqual(t, { steps: 2, spendSteps: 1, outsideSteps: 0, calls: 86, usd: 0.86, complete: true })
  assert.equal(stepCost(PLAN.steps[0]), 'Free')
  assert.equal(stepCost(PLAN.steps[1]), '~86 model calls, about $0.86')
  assert.equal(stepCost({ cost: 'spend', estimate: { usd: null } }), 'Spends (cost known once it runs)')
  assert.match(planIntro(PLAN), /2-step plan.*about \$0\.86.*nothing runs until you do/)
  assert.match(planIntro({ status: 'needs_input' }), /needs a few details/)
  assert.match(planIntro({ ...PLAN, steps: [PLAN.steps[0]] }), /no model calls that cost money/)
})

test('missing inputs become one form with only the unfilled fields', () => {
  const card = inputCard(PLAN)
  assert.equal(card.id, PLAN.id)
  assert.deepEqual(card.fields, [{ name: 'input.ad_a', label: 'Ad a', type: 'textarea', required: true }])
})

test('the change form edits people and removes steps', () => {
  const rows = editableSteps(PLAN)
  assert.deepEqual(rows.map((r) => [r.id, r.people]), [['s1', null], ['s2', 30]])
  rows[0].remove = true
  rows[1].people = '45'
  assert.deepEqual(changeSteps(rows), [{ id: 's2', tool: 'market_test', phase: 'test', args: { config: { name: 'ap', auto_personas: 45 } } }])
  rows[1].people = '9999'
  assert.equal(changeSteps(rows)[0].args.config.auto_personas, 500)
})

test('a step with an approved fallback says so on its visible line', () => {
  assert.equal(stepLine({ cost: 'spend', estimate: { calls: 3, usd: 0.03 }, people: 12, fallback: '{"run": "b"}', why: 'Hear the buyers.' }),
    '~3 model calls, about $0.03 · 12 people · Has a fallback · Hear the buyers.')
  assert.equal(stepLine({ cost: 'free', why: 'Read the verdict.' }), 'Read the verdict.')
})

test("lifting a stopped plan's cap posts to its lift-cap action", async () => {
  const calls = []
  await liftCap('apl_0123456789abcdef0123', async (url, options) => { calls.push([options.method, url]); return {} })
  assert.deepEqual(calls, [['POST', '/api/workspace/autopilot/plans/apl_0123456789abcdef0123/lift-cap']])
})

test('a stopped plan that still holds a cap keeps being polled, so "Lift the cap" can appear', () => {
  assert.equal(pollDelay({ status: 'stopped', caps_held: 1 }), 6000)
  assert.equal(pollDelay({ status: 'stopped', caps_held: 0 }), null)
  assert.equal(pollDelay({ status: 'done' }), null)
})
