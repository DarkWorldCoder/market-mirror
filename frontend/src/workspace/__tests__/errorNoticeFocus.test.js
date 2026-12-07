import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../../views/Home.vue', import.meta.url), 'utf8')

test('the top error notice is focusable and keeps role="alert"', () => {
  assert.match(src, /<p v-if="error"[^>]*role="alert"[^>]*tabindex="-1"|<p v-if="error"[^>]*tabindex="-1"[^>]*role="alert"/, 'error notice needs tabindex="-1" and role="alert"')
})

test('a new error moves focus to the notice', () => {
  assert.match(src, /watch\(error, \(value, before\) => \{/, 'error must be watched')
  assert.match(src, /errorNotice\.value\?\.focus\(\)/, 'a new error must focus the notice')
})

test('dismissing the error returns focus to the control that had it', () => {
  assert.match(src, /@click="dismissError"/, 'Dismiss must call dismissError')
  assert.match(src, /errorReturn = document\.activeElement/, 'the focused control must be remembered when the error appears')
  assert.match(src, /target\.focus\(\)/, 'dismiss must focus the remembered control')
})
