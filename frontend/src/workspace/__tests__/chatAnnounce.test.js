import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const loadHelper = async () => (await import('../chatAnnounce.js')).announcementFor
const runView = readFileSync(fileURLToPath(new URL('../../components/workspace/RunView.vue', import.meta.url)), 'utf8')

test('the chat thread is not itself a live region; a separate status line carries the announcement', () => {
  const chat = runView.match(/<div class="ws-chat"[^>]*>/)
  assert.ok(chat, 'the .ws-chat thread element is in RunView.vue')
  assert.ok(!/aria-live/.test(chat[0]), `the thread must not be aria-live: ${chat[0]}`)
  assert.match(runView, /<p class="sr-only" role="status" aria-live="polite">\{\{ lastAnnouncement \}\}<\/p>/)
})

test('a focus group reply announces one short line, not the transcript', async () => {
  const announcementFor = await loadHelper()
  const transcript = Array.from({ length: 120 }, (_, i) => ({ speaker: `P${i}`, text: 'a long remark that should not be read aloud' }))
  const msg = { role: 'assistant', who: 'Focus group of 6 people', text: 'Private verdict before → after the discussion:\n' + 'x'.repeat(500), transcript }
  const said = announcementFor(msg)
  assert.equal(said, 'Answer ready. Private verdict before → after the discussion:')
  assert.ok(!said.includes('\n'))
})

test('errors and short answers are announced in full, user messages are not', async () => {
  const announcementFor = await loadHelper()
  assert.equal(announcementFor({ role: 'assistant', text: 'Could not answer: timeout. Try again.' }), 'Could not answer: timeout.')
  assert.equal(announcementFor({ role: 'user', text: 'hello' }), '')
})

test('a reply with no text still gets a spoken line, and an empty focus group reply has no trailing space', async () => {
  const announcementFor = await loadHelper()
  assert.equal(announcementFor({ role: 'assistant', text: '' }), 'Answer ready.')
  assert.equal(announcementFor({ role: 'assistant', text: '', transcript: [{ speaker: 'P1', text: 'x' }] }), 'Answer ready.')
})
