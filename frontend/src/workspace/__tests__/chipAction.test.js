import test from 'node:test'
import assert from 'node:assert/strict'
import { chipAction, chipBehavior, needsInput, placeholderRange } from '../chipAction.js'
import { featureCatalog } from '../featureCatalog.js'
import { nextStepChips } from '../runCard.js'

const pick = (text, [s, e]) => text.slice(s, e)

test('chips that need something from the user fill the composer and select the placeholder', () => {
  const link = chipAction("Here's my product link")
  assert.equal(link.behavior, 'fill')
  assert.equal(link.text, "Here's my product link: <paste your link>")
  assert.equal(pick(link.text, link.select), '<paste your link>')

  const two = chipAction('Compare two ad headlines')
  assert.equal(two.behavior, 'fill')
  assert.equal(two.text, 'Compare these two ad headlines:\nA: <first ad headline>\nB: <second ad headline>')
  assert.equal(pick(two.text, two.select), '<first ad headline>')

  const price = chipAction('Test a price point')
  assert.equal(price.behavior, 'fill')
  assert.match(price.text, /^Test a price point: <price/)
  assert.match(pick(price.text, price.select), /^<price/)

  for (const s of ['Share my website', 'Paste the landing page URL', 'Describe my audience', "Here's my product", 'Try a different price']) {
    assert.equal(chipBehavior(s), 'fill', s)
  }
})

test('complete requests send at once', () => {
  for (const s of ['Show the objections', 'Why did people say no?', 'Compare my last two experiments', 'Show the landing page analysis',
    'What price should we charge?', 'Which audience should we target?', 'Test a price of $9 a month', 'My product is a fitness app',
    'Show my saved runs so I can explore the simulated audience.']) {
    const a = chipAction(s)
    assert.equal(a.behavior, 'send', s)
    assert.equal(a.text, s.trim())
  }
})

test('an unfinished prompt fills with the cursor at the end', () => {
  const a = chipAction({ label: 'Research', prompt: 'Research public buyer feedback for this product and cite the sources: ' })
  assert.equal(a.behavior, 'fill')
  assert.equal(a.text, 'Research public buyer feedback for this product and cite the sources: ')
  assert.deepEqual(a.select, [a.text.length, a.text.length])
  assert.equal(chipBehavior('Help me design a buyer survey for '), 'fill')
  assert.equal(chipBehavior('Ask the buyers…'), 'fill')
})

test('an explicit behaviour wins over the text', () => {
  assert.equal(chipAction({ label: 'Test a price point', behavior: 'send' }).behavior, 'send')
  const f = chipAction({ label: 'Show the objections', behavior: 'fill' })
  assert.equal(f.behavior, 'fill')
  assert.deepEqual(f.select, [f.text.length, f.text.length])
  assert.equal(chipAction(null).behavior, 'send')
  assert.equal(needsInput(''), '')
  assert.deepEqual(placeholderRange('a <b> c'), [2, 5])
  assert.equal(placeholderRange('no placeholder'), null)
})

test('run card chips: free views send, the price and follow-up chips fill', () => {
  const chips = nextStepChips({ run: 'fit', title: 'FitLoop', runs: [{ name: 'fit' }, { name: 'old', title: 'Old' }], files: ['config.json'],
    summary: { marketing: { objections: [{ label: 'Price' }], pricing: {}, by_segment: [{}, {}] } } }, 8)
  const by = Object.fromEntries(chips.map((c) => [c.id, c]))
  for (const id of ['why-no', 'map', 'compare', 'segments']) assert.equal(by[id].behavior, 'send', id)
  for (const id of ['cheaper', 'follow-up']) {
    assert.equal(by[id].behavior, 'fill', id)
    const a = chipAction(by[id])
    assert.equal(a.behavior, 'fill')
    assert.match(pick(a.text, a.select), /^<.+>$/, id)
  }
})

test('every featureCatalog entry says whether it fills or sends, and prompts that need input fill', () => {
  for (const f of featureCatalog) {
    assert.ok(f.behavior === 'fill' || f.behavior === 'send', f.id)
    if (f.prompt && needsInput(f.prompt)) assert.equal(f.behavior, 'fill', f.id)
  }
  assert.equal(featureCatalog.find((f) => f.id === 'research').behavior, 'fill')
  assert.equal(featureCatalog.find((f) => f.id === 'people').behavior, 'send')
  assert.equal(featureCatalog.find((f) => f.id === 'runs').behavior, 'send')
})
