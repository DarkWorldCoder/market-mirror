import assert from 'node:assert/strict'
import test from 'node:test'
import { splitForumPost } from '../forumPost.js'

const unpunctuated = Array.from({ length: 50 }, (_, i) => `word${i}`).join(' ')

test('a long post with no sentence break shows its text once', () => {
  assert.ok(unpunctuated.length >= 300)
  const { title, body } = splitForumPost(unpunctuated, true)
  assert.ok(title.endsWith('…'))
  assert.ok(title.length <= 121)
  assert.equal(`${title.slice(0, -1)} ${body}`, unpunctuated)
})

test('the fallback cuts a long word that has no space before the limit', () => {
  const text = 'x'.repeat(300)
  const { title, body } = splitForumPost(text, true)
  assert.equal(title, `${'x'.repeat(120)}…`)
  assert.equal(body, 'x'.repeat(180))
})

test('the hard cut never splits an emoji between the title and the body', () => {
  const text = 'a'.repeat(119) + '😀' + 'b'.repeat(180)
  const { title, body } = splitForumPost(text, true)
  assert.equal(title, `${'a'.repeat(119)}…`)
  assert.equal(body, '😀' + 'b'.repeat(180))
  assert.ok(!/[\ud800-\udbff]$/.test(title.slice(0, -1)))
})

test('a post with a sentence break is unchanged', () => {
  const text = 'Has anyone tried this for a small team? We switched last month and the setup took an afternoon.'
  assert.deepEqual(splitForumPost(text, true), {
    title: 'Has anyone tried this for a small team?',
    body: 'We switched last month and the setup took an afternoon.',
  })
})

test('short and mid-length posts keep the whole text as the title', () => {
  assert.deepEqual(splitForumPost('Short post', true), { title: 'Short post', body: '' })
  const mid = 'a'.repeat(100)
  assert.deepEqual(splitForumPost(mid, true), { title: mid, body: '' })
})

test('feed posts have no title', () => {
  assert.deepEqual(splitForumPost(unpunctuated, false), { title: '', body: unpunctuated })
})
