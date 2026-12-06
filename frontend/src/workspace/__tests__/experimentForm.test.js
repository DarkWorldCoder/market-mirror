import test from 'node:test'
import assert from 'node:assert/strict'
import { RECIPES, callLimitFor, clearDraft, draftKey, emptyForm, filterRecipes, firstOpenStep, fromWorkflowInputs, groupRecipes, loadDraft, saveDraft, spendTooLow, stepErrors, stepSummary, toWorkflowInputs } from '../experimentForm.js'
import { blankIdea } from '../formFill.js'

const ready = () => ({
  ...emptyForm('ads'), name: 'Fitloop', product: 'A running app for beginners', source_url: 'https://fitloop.app', audience: 'Beginners',
  country: 'India', region: 'Pune', variants: [{ ...blankIdea(0), text: 'Run your first 5k' }, { ...blankIdea(1), text: 'Couch to 5k in 8 weeks' }]
})

test('the tile search matches names and questions', () => {
  assert.deepEqual(filterRecipes(RECIPES, 'email').map((r) => r.id), ['email'])
  assert.deepEqual(filterRecipes(RECIPES, 'shipping returns').map((r) => r.id), ['ecommerce'])
  assert.equal(filterRecipes(RECIPES, '').length, RECIPES.length)
  assert.deepEqual(groupRecipes(RECIPES).map((g) => g.recipes.length), [4, 4, 3])
})

test('each step reports only its own problems', () => {
  const f = ready()
  for (const step of ['decision', 'product', 'audience', 'ideas', 'size']) assert.deepEqual(stepErrors(step, f), {}, step)
  assert.equal(firstOpenStep(f), 'review')
  assert.equal(firstOpenStep(emptyForm()), 'decision')
  assert.deepEqual(Object.keys(stepErrors('product', { ...f, name: '', source_url: 'fitloop' })), ['name', 'source_url'])
  assert.match(stepErrors('product', { ...f, recipe: 'saas' }).facts, /trial and billing/)
})

test('ideas: two to four, no duplicates, claims need a source', () => {
  const f = ready()
  f.variants.push({ ...blankIdea(2), text: 'run your first 5K ' })
  assert.match(stepErrors('ideas', f).text2, /Same as Version A/)
  f.variants[2].text = 'Trusted by 10,000 runners'
  assert.match(stepErrors('ideas', f).claim_evidence, /source/)
  assert.match(stepErrors('ideas', { ...f, variants: [f.variants[0]] }).variants, /at least 2/)
})

test('size limits', () => {
  assert.match(stepErrors('size', { ...ready(), people: 70 }).people, /between 4 and 60/)
  assert.match(stepErrors('size', { ...ready(), spend_limit: 500 }).spend_limit, /\$50/)
  assert.deepEqual(stepErrors('size', { ...ready(), spend_limit: 5, ad_budget: 2000 }), {})
})

test('summaries for collapsed steps', () => {
  const f = { ...ready(), spend_limit: 5 }
  assert.equal(stepSummary('decision', f), 'Ads or headlines')
  assert.equal(stepSummary('product', f), 'Fitloop · fitloop.app · A running app for beginners')
  assert.equal(stepSummary('audience', f), 'Beginners · Pune, India · English · Instagram')
  assert.equal(stepSummary('ideas', f), '2 ideas: “Run your first 5k”, “Couch to 5k in 8 weeks”')
  assert.equal(stepSummary('size', f), '20 people · spend limit $5')
})

test('saved inputs keep the city in the audience and round-trip', () => {
  const inputs = toWorkflowInputs(ready())
  assert.equal(inputs.audience, 'Beginners in Pune')
  assert.equal(inputs.variants[1].id, 'v2')
  const back = fromWorkflowInputs(inputs)
  assert.equal(back.audience, 'Beginners in Pune')
  assert.equal(back.auto.language, false)
})

test('a spend limit caps the call limit', () => {
  const quote = { suggested_call_limit: 12, calls_used: 0, estimated_calls: 4, usd_per_call: 0.005 }
  assert.equal(callLimitFor(quote, null), 12)
  assert.equal(callLimitFor(quote, 0.05), 10)
  assert.ok(spendTooLow(quote, 0.01))
  assert.ok(!spendTooLow(quote, 5))
})

test('drafts survive in storage and a broken storage is ignored', () => {
  const store = new Map()
  const storage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) }
  const key = draftKey('chat1', 'm1')
  assert.ok(saveDraft(key, { form: ready(), open: 'ideas' }, storage))
  assert.equal(loadDraft(key, storage).open, 'ideas')
  clearDraft(key, storage)
  assert.equal(loadDraft(key, storage), null)
  const broken = { getItem: () => { throw new Error('blocked') }, setItem: () => { throw new Error('blocked') }, removeItem: () => { throw new Error('blocked') } }
  assert.equal(loadDraft(key, broken), null)
  assert.equal(saveDraft(key, { form: ready() }, broken), false)
  clearDraft(key, broken)
})
