import test from 'node:test'
import assert from 'node:assert/strict'
import { focusGroupView, moved, personAnswer, shiftText, verdictWord } from '../focusGroup.js'

// the shape backend/app/services/focus_group.py run_group writes to focus_group.json
const FG = {
  version: 1, offer: 'FitLoop at $9 a month', goal: 'sign up', guide: ['What would make you try it?', 'Is $9 fair?'],
  participants: [
    { id: 'P1', segment: 'Students', pre: 2, post: 4, pre_text: 'Probably not, money is tight.', post_text: 'Probably yes after hearing P2.', agent_id: 368 },
    { id: 'P2', segment: 'Parents', pre: 4, post: 4, pre_text: 'Yes, mornings are busy.', post_text: 'Still yes.', agent_id: 12 },
    { id: 'P3', segment: 'Students', pre: 3, post: 2, pre_text: 'Maybe.', post_text: 'Probably not.', agent_id: 99 }
  ],
  transcript: [{ q: 0, speaker: 'Moderator', text: 'What would make you try it?' }, { q: 0, speaker: 'P1', segment: 'Students', text: 'A free week.' }],
  shift: { n: 3, mean_pre: 3, mean_post: 3.33, sd_pre: 1, sd_post: 1.15, changed: 2, moved_toward_group: 1, conformity_flag: false, reading: 'Private verdicts did not converge much during the discussion.' },
  themes: [{ title: 'Price feels high for students', tone: 'negative', who: ['P1', 'P3'], quote: 'money is tight' }, { title: 'Saves time', tone: 'positive', who: ['P2'], quote: '' }, { title: '' }],
  verdict_scale: ['No', 'Probably not', 'Maybe', 'Probably yes', 'Yes, definitely'],
  note: 'Simulated people in a simulated discussion.'
}

test('a saved focus group becomes topic, people before and after, the shift and themes', () => {
  const v = focusGroupView(FG)
  assert.equal(v.topic, 'FitLoop at $9 a month')
  assert.deepEqual(v.questions, ['What would make you try it?', 'Is $9 fair?'])
  assert.deepEqual(v.people.map((p) => [p.id, p.before, p.after, p.move, p.agentId]), [
    ['P1', 'Probably not', 'Probably yes', 'up', 368], ['P2', 'Probably yes', 'Probably yes', 'same', 12], ['P3', 'Maybe', 'Probably not', 'down', 99]])
  assert.deepEqual(v.shift, { n: 3, changed: 2, before: 3, after: 3.33, direction: 'up', converged: false, reading: 'Private verdicts did not converge much during the discussion.' })
  assert.equal(shiftText(v.shift), '3 → 3.33 (out of 5)')
  assert.equal(v.themes.length, 2)
  assert.equal(v.themes[1].tone, 'positive')
  assert.equal(v.transcript[0].moderator, true)
})

test('without the file the chat summary still shows the shift and theme titles', () => {
  const v = focusGroupView(null, { shift: { n: 4, mean_pre: 3.5, mean_post: 4, changed: 3, conformity_flag: true }, themes: ['Trust', 'Price'], guide: ['Would you pay?'] })
  assert.equal(v.topic, 'Would you pay?')
  assert.equal(v.shift.converged, true)
  assert.deepEqual(v.themes.map((t) => t.title), ['Trust', 'Price'])
  assert.deepEqual(v.people, [])
  const empty = focusGroupView({})
  assert.equal(empty.shift, null)
  assert.equal(empty.topic, 'Moderated discussion')
})

test('verdict words and moves', () => {
  assert.equal(verdictWord(5), 'Yes, definitely')
  assert.equal(verdictWord(0), '')
  assert.equal(verdictWord(null), '')
  assert.equal(moved(2, 2), 'same')
  assert.equal(moved(null, 2), '')
})

test('one person answer: name, question and reply, refused when empty', () => {
  assert.deepEqual(personAnswer({ kind: 'ask', agent_id: 368, name: 'Ishita Deshmukh', segment: 'Students', question: 'What do you like?', reply: 'The short workouts.', run: 'market3000_mixed', usd: 0.005 }),
    { id: '368', name: 'Ishita Deshmukh', segment: 'Students', question: 'What do you like?', reply: 'The short workouts.', run: 'market3000_mixed', calls: 1, usd: 0.005 })
  assert.equal(personAnswer({ agent_id: 1, reply: '  ' }), null)
  assert.equal(personAnswer({ agent_id: 7, reply: 'Hi' }).name, 'Person 7')
  assert.equal(personAnswer(null), null)
})
