import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../../components/workspace/RunView.vue', import.meta.url), 'utf8')

test('suggestion options have ids the textarea can point at', () => {
  assert.match(src, /:id="`\$\{tabId\}-suggest-\$\{i\}`"/, 'each suggestion option needs an id')
  assert.match(src, /:id="`\$\{tabId\}-suggest`"/, 'the suggestion listbox needs an id')
})

test('textarea exposes combobox state for the suggestion list', () => {
  assert.match(src, /role="combobox"/, 'the textarea must have role combobox')
  assert.match(src, /:aria-expanded="showSuggest \? 'true' : 'false'"/, 'aria-expanded must follow whether the list is shown')
  assert.match(src, /:aria-controls="showSuggest \? `\$\{tabId\}-suggest` : undefined"/, 'aria-controls must reference the listbox while shown')
  assert.match(src, /:aria-activedescendant="showSuggest \? `\$\{tabId\}-suggest-\$\{Math\.min\(active, suggestions\.length - 1\)\}` : undefined"/, 'aria-activedescendant must point at an option that exists (active clamped to the list length)')
})
