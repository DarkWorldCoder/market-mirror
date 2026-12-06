import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { CHAT_NAV_KEY, chatNavigator, personRef, runFromHref } from '../chatNav.js'

function recorder() {
  const calls = []
  const h = (name) => (...args) => calls.push([name, ...args])
  return { calls, handlers: { openRun: h('openRun'), askPerson: h('askPerson'), focusGroup: h('focusGroup'), compare: h('compare'), draft: h('draft'), openExperiments: h('openExperiments') } }
}

test('the navigator passes checked arguments to the chat handlers', () => {
  const { calls, handlers } = recorder()
  const nav = chatNavigator(handlers)
  assert.equal(nav.openRun(' fitloop ', 'people'), true)
  assert.equal(nav.openRun('fitloop'), true)
  assert.equal(nav.askPerson('fitloop', { agent_id: 368, name: 'Ishita Deshmukh', segment: 'Students' }), true)
  assert.equal(nav.askPerson('fitloop', { id: '7' }), true)
  assert.equal(nav.focusGroup('fitloop'), true)
  assert.equal(nav.compare('a', 'b'), true)
  assert.equal(nav.draft('Ask about '), true)
  assert.equal(nav.openExperiments(), true)
  assert.deepEqual(calls, [
    ['openRun', 'fitloop', 'people'], ['openRun', 'fitloop', 'results'],
    ['askPerson', 'fitloop', { id: '368', name: 'Ishita Deshmukh', segment: 'Students' }],
    ['askPerson', 'fitloop', { id: '7', name: '', segment: '' }],
    ['focusGroup', 'fitloop'], ['compare', 'a', 'b'], ['draft', 'Ask about '], ['openExperiments']
  ])
})

test('bad input does nothing and returns false', () => {
  const { calls, handlers } = recorder()
  const nav = chatNavigator(handlers)
  assert.equal(nav.openRun(''), false)
  assert.equal(nav.openRun(null), false)
  assert.equal(nav.askPerson('fitloop', { name: 'No id' }), false)
  assert.equal(nav.askPerson('', { id: 1 }), false)
  assert.equal(nav.compare('a', 'a'), false)
  assert.equal(nav.compare('a', ''), false)
  assert.equal(nav.draft('   '), false)
  assert.equal(nav.focusGroup(undefined), false)
  assert.deepEqual(calls, [])
  // a chat without a handler: the method exists and is a no-op
  const empty = chatNavigator({})
  assert.equal(empty.openRun('x'), false)
  assert.equal(chatNavigator(null).openExperiments(), false)
  assert.ok(Object.isFrozen(empty))
})

test('person ids come from agent_id or id', () => {
  assert.deepEqual(personRef({ agent_id: 0, name: 'Zero' }), { id: '0', name: 'Zero', segment: '' })
  assert.equal(personRef({ agent_id: NaN }), null)
  assert.equal(personRef('368'), null)
})

test('app links to a run are recognised for the chat; other links are not', () => {
  assert.equal(runFromHref('/workspace/runs/market3000_mixed'), 'market3000_mixed')
  assert.equal(runFromHref('/workspace/runs/fit%20loop?tab=people'), 'fit loop')
  assert.equal(runFromHref('http://127.0.0.1:3000/workspace/runs/a', 'http://127.0.0.1:3000'), 'a')
  assert.equal(runFromHref('https://evil.example/workspace/runs/a', 'http://127.0.0.1:3000'), '')
  assert.equal(runFromHref('/workspace/reports'), '')
  assert.equal(runFromHref('/workspace/runs/a/b'), '')
  assert.equal(runFromHref('javascript:alert(1)'), '')
})

test('the chat provides the navigator and in-chat components use it', () => {
  const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8')
  assert.equal(CHAT_NAV_KEY, 'chatNav')
  assert.match(read('../../components/workspace/ChatWorkspace.vue'), /provideChatNav\(\{/)
  for (const file of ['overview/IntentPanel.vue', 'overview/SpendPanel.vue', 'overview/TrustPanel.vue', 'overview/LiveNow.vue']) {
    const src = read(`../../components/workspace/${file}`)
    assert.doesNotMatch(src, /:to="`\/workspace\/runs\//, file)
    assert.match(src, /<ChatRunLink /, file)
  }
})

test('a chat page has exactly one h1: the welcome heading, or the chat title once it has messages', () => {
  const chat = readFileSync(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url), 'utf8')
  const tpl = chat.slice(0, chat.indexOf('<script'))
  assert.equal((tpl.match(/<h1[ >]/g) || []).length, 2)
  // one sits in the empty state (v-if), the other inside the v-else message list, so only one renders at a time
  assert.match(tpl, /<div v-if="!messages.length" class="direct-welcome">[\s\S]*?<h1>/)
  assert.match(tpl, /<div v-else class="direct-messages">\s*<!--[^>]*-->\s*<h1 class="sr-only">\{\{ chatHeading \}\}<\/h1>/)
})
