import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createIdleQueue } from '../idleQueue.js'
import { chatNavigator } from '../chatNav.js'

const chat = () => readFileSync(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url), 'utf8')

test('while an answer is on its way, card actions wait in order and each runs once', () => {
  let busy = true
  const ran = []
  const q = createIdleQueue({ isBusy: () => busy })
  assert.equal(q.run('Opening A', () => ran.push('A'), 'run:A'), true)
  assert.equal(q.run('The comparison', () => ran.push('compare'), 'compare:A:B'), true)
  assert.equal(q.run('Opening A', () => ran.push('A again'), 'run:A'), true, 'a duplicate waits once')
  assert.deepEqual(q.pending.value.map((p) => p.label), ['Opening A', 'The comparison'])
  assert.equal(q.flush(), false, 'still busy: nothing runs')
  busy = false
  assert.equal(q.flush(), true)
  assert.deepEqual(ran, ['A', 'compare'], 'a later action never replaces an earlier one')
  assert.deepEqual(q.pending.value, [])
  q.run('Opening B', () => ran.push('B'))
  assert.deepEqual(ran, ['A', 'compare', 'B'], 'idle: runs at once')
  busy = true; q.run('Opening C', () => ran.push('C')); q.cancel(); busy = false; q.flush()
  assert.deepEqual(ran, ['A', 'compare', 'B'])
  assert.equal(q.run('x', null), false)
})

test('an action that makes the chat busy again leaves the rest waiting for the next idle moment', () => {
  let busy = true
  const ran = []
  const q = createIdleQueue({ isBusy: () => busy })
  q.run('Opening A', () => { ran.push('A'); busy = true }, 'a')
  q.run('Opening B', () => ran.push('B'), 'b')
  busy = false
  q.flush()
  assert.deepEqual(ran, ['A'])
  busy = false
  q.flush()
  assert.deepEqual(ran, ['A', 'B'])
})

test('switching chats drops what was waiting for the old chat (finding A)', () => {
  let busy = true, id = 'chat-1'
  const ran = []
  const q = createIdleQueue({ isBusy: () => busy, scope: () => id })
  q.run('Opening A', () => ran.push('A'), 'a')
  id = 'chat-2'; busy = false
  q.flush()
  assert.deepEqual(ran, [], 'never flushes into the chat that was opened')
  const src = chat()
  assert.match(src, /createIdleQueue\(\{ isBusy: \(\) => busy\.value \|\| openingEvidence\.value, scope: \(\) => conversationId\.value \}\)/)
  assert.match(src, /waiting\.cancel\(\); draftRun\.value = ''/)
  // opening a view without a send (openingEvidence only) still flushes: the watch covers both flags
  assert.match(src, /watch\(\(\) => busy\.value \|\| openingEvidence\.value, \(b\) => \{ if \(!b\) nextTick\(\(\) => waiting\.flush\(\)\) \}\)/)
  assert.match(src, /const openingEvidence = ref\(false\)/)
})

test('a handler that cannot act makes the navigator return false, so callers keep their state', () => {
  const nav = chatNavigator({ openRun: () => false, compare: () => undefined })
  assert.equal(nav.openRun('a'), false)
  assert.equal(nav.compare('a', 'b'), true)
})

test('card drafts never wipe a half-typed message and change the run only on send (finding B)', () => {
  const src = chat()
  assert.match(src, /const prefix = `\$\{typed\.trimEnd\(\)\}\\n\\n`/)
  assert.match(src, /draftRun\.value = run\n  offerDraft\(chipAction\(\{ prompt: text, behavior: 'fill' \}\)\)/)
  assert.match(src, /if \(draftRun\.value\) \{ selectedRun\.value = draftRun\.value; draftRun\.value = '' \}/)
  assert.match(src, /draft: \(text\) => \{ offerDraft\(/)
  // the ask / focus / draft path no longer sets the selected run directly
  const action = src.slice(src.indexOf('function runCardAction'), src.indexOf('// [chat-inline] anything rendered inside a chat message'))
  assert.doesNotMatch(action.replace(/selectedRun\.value = run; send\(prompt/, ''), /selectedRun\.value = run/)
})

test('the waiting line lists every waiting action with Cancel; Compare clears its picks only when it acted', () => {
  assert.match(chat(), /waiting\.pending\.value\.map\(\(p\) => p\.label\)\.join\(', then '\)/)
  const xo = readFileSync(new URL('../../components/workspace/chat/ExperimentsOverview.vue', import.meta.url), 'utf8')
  assert.match(xo, /if \(picked\.value\.length === 2 && nav\?\.compare\(picked\.value\[0\], picked\.value\[1\]\)\) picked\.value = \[\]/)
})
