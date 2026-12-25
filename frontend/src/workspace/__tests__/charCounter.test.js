import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { charCount, pasteCut, endsPasteNotice } from '../setupFields.js'

test('the counter shows used over limit', () => {
  assert.equal(charCount('abc', 5), '3 / 5')
  assert.equal(charCount('', 5000), '0 / 5000')
  assert.equal(charCount(undefined, 8000), '0 / 8000')
})

test('a paste is cut when the result would pass the limit', () => {
  assert.equal(pasteCut('', 0, 0, 'x'.repeat(6), 5), true)
  assert.equal(pasteCut('ab', 2, 2, 'cd', 5), false)
  assert.equal(pasteCut('abcd', 1, 3, 'XYZ', 5), false)
  assert.equal(pasteCut('abcd', 1, 3, 'XYZW', 5), true)
})

test('the input event of a paste does not clear its own notice', () => {
  assert.equal(endsPasteNotice('insertFromPaste'), false)
  assert.equal(endsPasteNotice('insertText'), true)
  assert.equal(endsPasteNotice('deleteContentBackward'), true)
  assert.equal(endsPasteNotice(undefined), true)
})

test('each long field in Home.vue passes its input event to clearPaste', () => {
  const home = readFileSync(new URL('../../views/Home.vue', import.meta.url), 'utf8')
  const wired = home.match(/@input="clearPaste\([^"]*\$event\)"/g) ?? []
  assert.equal(wired.length, 3)
  assert.equal((home.match(/@paste="onPaste\(/g) ?? []).length, 3)
})
