import test from 'node:test'
import assert from 'node:assert/strict'
import { spokenAnswer } from '../spokenAnswer.js'

test('finished answers are announced once: punctuation in the answer is spoken as written', () => {
  assert.equal(spokenAnswer('Price is 9 (USD) for my_var'), 'Price is 9 (USD) for my_var')
  assert.equal(spokenAnswer('**Bold** and `code` [docs](https://example.com)'), 'Bold and code docs')
  assert.equal(spokenAnswer('# Title\n> quoted\n| a | b |'), 'Title quoted a b')
})

test('long finished answers are cut to the announcement limit with an ellipsis', () => {
  const out = spokenAnswer('word '.repeat(100))
  assert.ok(out.length <= 160, 'within the limit')
  assert.ok(out.endsWith('…'))
})
