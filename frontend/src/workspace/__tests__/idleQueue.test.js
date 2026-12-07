import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createIdleQueue } from '../idleQueue.js'
import { chatNavigator } from '../chatNav.js'

test('while an answer is on its way, a card action waits and then runs once; the latest one wins', () => {
  let busy = true
  const ran = []
  const q = createIdleQueue({ isBusy: () => busy })
  assert.equal(q.run('Opening A', () => ran.push('A')), true)
  assert.equal(q.run('The comparison', () => ran.push('compare')), true)
  assert.deepEqual(ran, [])
  assert.equal(q.pending.value.label, 'The comparison')
  assert.equal(q.flush(), false, 'still busy: nothing runs')
  busy = false
  assert.equal(q.flush(), true)
  assert.deepEqual(ran, ['compare'])
  assert.equal(q.pending.value, null)
  assert.equal(q.flush(), false, 'runs once')
  // idle: runs at once
  q.run('Opening B', () => ran.push('B'))
  assert.deepEqual(ran, ['compare', 'B'])
  // cancel drops the waiting action
  busy = true; q.run('Opening C', () => ran.push('C')); q.cancel(); busy = false; q.flush()
  assert.deepEqual(ran, ['compare', 'B'])
  assert.equal(q.run('x', null), false)
})

test('a handler that cannot act makes the navigator return false, so callers keep their state', () => {
  const nav = chatNavigator({ openRun: () => false, compare: () => undefined })
  assert.equal(nav.openRun('a'), false)
  assert.equal(nav.compare('a', 'b'), true)
})

test('the chat wires run links, compare and views through the waiting queue and shows it with Cancel', () => {
  const chat = readFileSync(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url), 'utf8')
  assert.match(chat, /openRun: \(run, tab\) => waiting\.run\(/)
  assert.match(chat, /compare: \(a, b\) => waiting\.run\(/)
  assert.match(chat, /openExperiments: \(\) => waiting\.run\(/)
  assert.match(chat, /watch\(busy, \(b\) => \{ if \(!b\) nextTick\(\(\) => waiting\.flush\(\)\) \}\)/)
  assert.match(chat, /opens when the current answer is done\.<\/span><button type="button" @click="waiting\.cancel\(\)">Cancel<\/button>/)
  // Compare in the overview clears its picks only when the navigator acted
  const xo = readFileSync(new URL('../../components/workspace/chat/ExperimentsOverview.vue', import.meta.url), 'utf8')
  assert.match(xo, /if \(picked\.value\.length === 2 && nav\?\.compare\(picked\.value\[0\], picked\.value\[1\]\)\) picked\.value = \[\]/)
})
