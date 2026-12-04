import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runLink, runPageLink } from '../../router/links.js'

test('runLink opens a saved run as a card in the chat', () => {
  assert.deepEqual(runLink('acme_q4'), { path: '/', query: { run: 'acme_q4', show: 'reports' } })
  assert.deepEqual(runLink('acme_q4', 'audience'), { path: '/', query: { run: 'acme_q4', show: 'audience' } })
  assert.deepEqual(runLink(null, ''), { path: '/', query: { run: '', show: 'reports' } })
})

test('runPageLink encodes the run folder once', () => {
  assert.equal(runPageLink('acme q4#2'), '/workspace/runs/acme%20q4%232')
  assert.equal(runPageLink(''), '/workspace/runs/')
})

test('overview panels and the run card build run links through the helpers, not by hand', () => {
  const files = ['overview/IntentPanel.vue', 'overview/LiveNow.vue', 'overview/SpendPanel.vue', 'overview/TrustPanel.vue', 'RunChatCard.vue', 'CompareRuns.vue', 'WorkspaceOverview.vue']
  for (const f of files) {
    const src = readFileSync(new URL(`../../components/workspace/${f}`, import.meta.url), 'utf8')
    assert.doesNotMatch(src, /`\/workspace\/runs\/\$\{/, `${f} builds a run page URL by hand`)
    assert.doesNotMatch(src, /query:\s*\{\s*run:/, `${f} builds a chat run link by hand`)
  }
})
