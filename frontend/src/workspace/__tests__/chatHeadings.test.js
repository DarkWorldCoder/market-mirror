import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8')

test('overview panels take a heading level, and the chat cards put them under their own h3 and h4', () => {
  for (const f of ['IntentPanel', 'ObjectionsPanel', 'TrustPanel', 'SpendPanel']) {
    const src = read(`../../components/workspace/overview/${f}.vue`)
    assert.match(src, /headingLevel: \{ type: Number, default: 2 \}/, f)
    assert.match(src, /<h2 :id="headingId" :aria-level="headingLevel === 2 \? undefined : headingLevel">/, f)
  }
  assert.match(read('../../components/workspace/overview/TrustPanel.vue'), /<h3 :aria-level="headingLevel === 2 \? undefined : headingLevel \+ 1">Locked forecasts<\/h3>/)
  const xo = read('../../components/workspace/chat/ExperimentsOverview.vue')
  for (const f of ['IntentPanel', 'ObjectionsPanel', 'TrustPanel', 'SpendPanel']) assert.match(xo, new RegExp(`<${f} :heading-level="4" `), f)
  assert.match(xo, /<h4 :id="`\$\{uid\}-runs`">Every run/)
})

test('the chat h1 follows the saved title reactively, not a one-off storage read', () => {
  const chat = read('../../components/workspace/ChatWorkspace.vue')
  assert.match(chat, /window\.addEventListener\('mm-chats-updated', readSavedTitle\)/)
  assert.match(chat, /const chatHeading = computed\(\(\) => String\(savedTitle\.value \|\|/)
  assert.doesNotMatch(chat.slice(chat.indexOf('const chatHeading'), chat.indexOf('const chatHeading') + 200), /stored\(\)/)
})

test('every overview panel takes the level, and the dashboard card passes 4 to each (incl. the single-panel view)', () => {
  for (const f of ['ActivityCalendar', 'AudiencesPanel', 'LiveNow']) {
    const src = read(`../../components/workspace/overview/${f}.vue`)
    assert.match(src, /headingLevel: \{ type: Number, default: 2 \}/, f)
    assert.match(src, /:aria-level="headingLevel === 2 \? undefined : headingLevel"/, f)
  }
  const card = read('../../components/workspace/ChatViewCard.vue')
  for (const tag of ['component :is="panelComponent" v-bind="panelProps"', 'LiveNow', 'ActivityCalendar', 'AudiencesPanel', 'IntentPanel', 'ObjectionsPanel', 'TrustPanel', 'SpendPanel']) {
    assert.match(card, new RegExp('<' + tag.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '[^>]*:heading-level="4"'), tag)
  }
})
