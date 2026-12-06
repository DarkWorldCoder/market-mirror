import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { chatExportLabel, escapeMarkdownLabel } from '../chatExportLabel.js'

test('teammate messages export under their email, own messages as You', () => {
  const teammate = { role: 'user', author: { id: 'acc-2', email: 'sam@example.com' } }
  assert.equal(chatExportLabel(teammate, 'acc-1'), 'sam@example.com')
  assert.equal(chatExportLabel({ role: 'user', author: { id: 'acc-1', email: 'me@example.com' } }, 'acc-1'), 'You')
  assert.equal(chatExportLabel({ role: 'user' }, 'acc-1'), 'You')
  assert.equal(chatExportLabel({ role: 'assistant' }, 'acc-1'), 'MarketMirror')
})

test('team notes are marked in the export', () => {
  const note = { role: 'user', kind: 'comment', author: { id: 'acc-2', email: 'sam@example.com' } }
  assert.equal(chatExportLabel(note, 'acc-1'), 'sam@example.com · Team note')
  assert.equal(chatExportLabel({ role: 'user', kind: 'comment', author: { id: 'acc-1' } }, 'acc-1'), 'You · Team note')
})

test('speaker labels escape Markdown punctuation', () => {
  assert.equal(escapeMarkdownLabel('sam@example.com [team]*'), 'sam@example\\.com \\[team\\]\\*')
  assert.equal(escapeMarkdownLabel('sam&team@example.com'), 'sam\\&team@example\\.com')
})

test('exportChat prefers the signed-in account id and falls back to the hosted account id', () => {
  const source = readFileSync(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url), 'utf8')
  assert.match(source, /escapeMarkdownLabel\(chatExportLabel\(m, account\.value\.account\?\.id \|\| cloudAccount\.value\?\.account\?\.id\)\)/)
})
