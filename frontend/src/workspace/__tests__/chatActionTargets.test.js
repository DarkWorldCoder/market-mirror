import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// Message action buttons (copy, retry, download, edit) must be at least 40px on phones (#564).
const read = (path) => readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')
const css = read('../../assets/workspace-features.css')

test('message action buttons have a 40px minimum hit area on phone width', () => {
  const phone = css.match(/\/\* phone: comfortable taps[\s\S]*?\n\}/)?.[0] || ''
  const rule = phone.match(/\.ws \.direct-chat \.direct-messages \.direct-message-actions button \{([^}]*)\}/)?.[1] || ''
  assert.ok(rule, 'the phone rule for message action buttons exists')
  assert.match(rule, /min-height:\s*40px/, 'min-height is 40px')
  assert.match(rule, /min-width:\s*40px/, 'min-width is 40px')
})
