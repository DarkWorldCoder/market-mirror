import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as chat from '../agentChat.js'

const src = readFileSync(new URL('../../components/workspace/agent/ApprovalCard.vue', import.meta.url), 'utf8')

test('approval card announces itself and focuses its heading', () => {
  assert.match(src, /role="status"[^>]*aria-live="polite"|aria-live="polite"[^>]*role="status"/, 'approval card needs a polite live region')
  assert.match(src, /<header[^>]*tabindex="-1"/, 'approval card heading must be focusable')
  assert.match(src, /heading\.value\?\.focus\(\)/, 'approval card must move focus to its heading')
  assert.match(src, /consumeApprovalAnnouncement\(props\.card, props\.answered\)/, 'mount must consume the arrival, not announce every mount')
  assert.match(src, /approvalFocusWanted\(document\.activeElement\)/, 'focus must respect the typing guard')
})

test('a live approval request is announced once, and a re-mount stays quiet', () => {
  const state = chat.newTurnState()
  chat.reduceAgentEvent(state, 'approval_request', { id: 'ap_focus_1', kind: 'spend', title: 'Run the test?' })
  const card = state.cards.find((c) => c.type === 'approval').card
  assert.equal(chat.consumeApprovalAnnouncement(card, null), 'Approval needed: Run the test?')
  assert.equal(chat.consumeApprovalAnnouncement(card, null), null, 'second mount (thread switch, scroll back) is silent')
})

test('an answered approval is never announced', () => {
  const state = chat.newTurnState()
  chat.reduceAgentEvent(state, 'approval_request', { id: 'ap_focus_2', kind: 'limit', title: 'Limit' })
  const card = state.cards.find((c) => c.type === 'approval').card
  assert.equal(chat.consumeApprovalAnnouncement(card, 'Run'), null)
  assert.equal(chat.consumeApprovalAnnouncement(card, null), null, 'the arrival was used up by the answered mount')
})

test('a card that never arrived live (restored or re-rendered) is not announced', () => {
  assert.equal(chat.consumeApprovalAnnouncement({ id: 'ap_never_seen', title: 'Old' }, null), null)
})

test('focus moves unless the person is typing in a field', () => {
  assert.equal(chat.approvalFocusWanted(null), true)
  assert.equal(chat.approvalFocusWanted({ tagName: 'BUTTON' }), true)
  assert.equal(chat.approvalFocusWanted({ tagName: 'BODY' }), true)
  assert.equal(chat.approvalFocusWanted({ tagName: 'TEXTAREA' }), false)
  assert.equal(chat.approvalFocusWanted({ tagName: 'INPUT' }), false)
  assert.equal(chat.approvalFocusWanted({ tagName: 'SELECT' }), false)
  assert.equal(chat.approvalFocusWanted({ tagName: 'DIV', isContentEditable: true }), false)
})
