import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { ref } from 'vue'
import { createChatForms } from '../../components/workspace/forms/chatForms.js'
import { applyFill, blankIdea } from '../formFill.js'

const source = (rel) => readFileSync(fileURLToPath(new URL(`../../${rel}`, import.meta.url)), 'utf8')

test('the newest claim gets the composer, a released form lets go, and questions go to the chat', () => {
  const forms = createChatForms({ model: ref('m_' + 'a'.repeat(24)) })
  const filled = []
  const old = { id: 'old', fill: (t) => { filled.push(['old', t]); return true } }
  const latest = { id: 'new', fill: (t) => { filled.push(['new', t]); return true } }
  const dropOld = forms.claim(old)
  const dropNew = forms.claim(latest)
  assert.equal(forms.take('runners in Pune, budget $5'), true)
  assert.deepEqual(filled, [['new', 'runners in Pune, budget $5']])
  // a question about the runs is for the chat, even when it names a country
  assert.equal(forms.take('Can you compare my last two runs for India?'), false)
  assert.equal(forms.take('what does this cost'), false)
  dropNew()
  forms.take('beginners in Nairobi')
  assert.deepEqual(filled.at(-1), ['old', 'beginners in Nairobi'])
  dropOld()
  assert.equal(forms.take('beginners in Nairobi'), false)
  forms.paused.value = true
  forms.claim(latest)
  assert.equal(forms.take('beginners in Nairobi'), false)
  const before = forms.generation.value
  forms.releaseAll()
  assert.equal(forms.generation.value, before + 1)
  assert.equal(forms.model.value, 'm_' + 'a'.repeat(24))
})

test('an old form claims the composer only while it is the newest message or in use', () => {
  const chat = source('components/workspace/ChatWorkspace.vue')
  assert.match(chat, /<ChatExperimentForm[^>]*:latest="m\.id === lastMessageId"/)
  assert.match(chat, /chatForms\.take\(text\)\) return\n chatForms\.releaseAll\(\)/)
  assert.match(chat, /createChatForms\(\{ model: selectedModel \}\)/)
  const form = source('components/workspace/forms/ChatExperimentForm.vue')
  assert.match(form, /latest: \(\) => props\.latest, root: rootEl/)
})

test('people over the limit are set to 60 and the person is told', () => {
  const form = { variants: [blankIdea(0), blankIdea(1)], people: 20, auto: {} }
  const over = applyFill(form, { people: 200 })
  assert.equal(over.form.people, 60)
  assert.match(over.notes[0], /200 people is more than one comparison takes, so it is set to 60/)
  assert.match(applyFill(form, { people: 2 }).notes[0], /2 people is too few, so it is set to 4/)
  assert.deepEqual(applyFill(form, { people: 40 }).notes, [])
})

test('the agent card fills from typing but never sends a guess on its own', () => {
  const card = source('components/workspace/agent/MissingInputsCard.vue')
  const fill = card.slice(card.indexOf('function fillFromText'), card.indexOf('useChatForm('))
  assert.ok(fill.length > 100)
  assert.doesNotMatch(fill, /submit\(/)
  assert.match(fill, /sendEl\.value\?\.focus\(\)/)
})

test('the step form: one tool-free call, a document input, labelled idea errors and Escape', () => {
  const form = source('components/workspace/forms/ChatExperimentForm.vue')
  assert.match(form, /api\('\/api\/workflows\/extract'/)
  assert.doesNotMatch(form, /\/api\/workspace\/chat/)
  assert.match(form, /<input type="file" accept="\.pdf,\.md,\.txt"/)
  assert.match(form, /:aria-describedby="err\('ideas', `label\$\{n\}`\)"/)
  assert.match(form, /:id="fid\(`label\$\{n\}-e`\)"/)
  assert.match(form, /@keydown\.esc="onEscape"/)
  assert.match(form, /if \(field === 'recipe'\)/)
  assert.match(form, /if \(field === 'platform'\)/)
})

test('after approval the run screen counts every version', () => {
  const home = source('views/Home.vue')
  assert.doesNotMatch(home, /'AB'\[/)
  assert.doesNotMatch(home, /people\.length \|\| 0\) \* 2\b/)
  assert.match(home, /\* \(inputs\.value\.variants\?\.length \|\| 2\)/)
})
