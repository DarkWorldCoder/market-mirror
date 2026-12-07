import test from 'node:test'
import assert from 'node:assert/strict'
import { applyFill, blankIdea, defaultCurrency, defaultLanguage, extractFields, fillFields, findMoney, findPlaces, findUrls, isQuestion, nameFromHost } from '../formFill.js'

const form = () => ({ recipe: '', name: '', source_url: '', product: '', facts: '', audience: '', country: '', region: '', language: 'English',
  platform: 'instagram', variants: [blankIdea(0), blankIdea(1)], people: 20, spend_limit: null, ad_budget: null, currency: 'USD', auto: { language: true, currency: true } })

test('the example from the brief fills product, link, audience, ideas and budget', () => {
  const f = extractFields("it's a running app for beginners in India, link fitloop.app, test 'Run your first 5k' vs 'Couch to 5k in 8 weeks', budget $5")
  assert.equal(f.product, 'A running app for beginners')
  assert.equal(f.audience, 'Beginners')
  assert.equal(f.country, 'India')
  assert.equal(f.url, 'https://fitloop.app')
  assert.equal(f.nameFromUrl, 'Fitloop')
  assert.deepEqual(f.variants, ['Run your first 5k', 'Couch to 5k in 8 weeks'])
  assert.equal(f.spendLimit, 5)
  assert.equal(f.unplaced, undefined)
  const { form: next, changed } = applyFill(form(), f)
  assert.equal(next.name, 'Fitloop')
  assert.equal(next.recipe, 'ads')
  assert.deepEqual(next.variants.map((v) => v.text), ['Run your first 5k', 'Couch to 5k in 8 weeks'])
  assert.equal(next.currency, 'INR')
  for (const key of ['name', 'source_url', 'product', 'audience', 'country', 'variants', 'spend_limit']) assert.ok(changed.includes(key), key)
})

test('"X vs Y" without quotes becomes two ideas', () => {
  const f = extractFields('compare Free delivery today vs 20% off your first order')
  assert.deepEqual(f.variants, ['Free delivery today', '20% off your first order'])
})

test('three ideas with vs. and curly quotes', () => {
  assert.deepEqual(extractFields('test “Sleep better tonight” vs. “Wake up rested” vs. “Fall asleep in 10 minutes”').variants,
    ['Sleep better tonight', 'Wake up rested', 'Fall asleep in 10 minutes'])
})

test('test X or Y only splits after a test verb', () => {
  assert.deepEqual(extractFields('test Learn Spanish fast or Speak Spanish in 30 days').variants, ['Learn Spanish fast', 'Speak Spanish in 30 days'])
  assert.equal(extractFields('busy parents who cook or order in').variants, undefined)
})

test('labelled lines fill fields directly', () => {
  const f = extractFields('Name: PocketCoach\nAudience: first-time managers\nCountry: Kenya\nA: Lead your team from day one\nB: Become the boss people remember\nPeople: 40')
  assert.equal(f.name, 'PocketCoach')
  assert.equal(f.audience, 'First-time managers')
  assert.equal(f.country, 'Kenya')
  assert.deepEqual(f.variants, ['Lead your team from day one', 'Become the boss people remember'])
  assert.equal(f.people, 40)
})

test('"Name is a ..." gives the name and the one line', () => {
  const f = extractFields('FitLoop is a home workout app for busy parents in Kathmandu.')
  assert.equal(f.name, 'FitLoop')
  assert.equal(f.product, 'A home workout app for busy parents')
  assert.equal(f.audience, 'Busy parents')
  assert.equal(f.country, 'Nepal')
  assert.equal(f.region, 'Kathmandu')
})

test('called X', () => {
  const f = extractFields("we sell a meal kit called Dabba Box for office workers in Bengaluru")
  assert.equal(f.name, 'Dabba Box')
  assert.equal(f.country, 'India')
  assert.equal(f.region, 'Bengaluru')
  assert.equal(f.audience, 'Office workers')
  assert.equal(extractFields("it's called Kitab Club").name, 'Kitab Club')
  // a mascot's name is not the product's name
  const mascot = extractFields('the mascot is a purple fox called Zip')
  assert.equal(mascot.name, undefined)
  assert.ok(mascot.unplaced.includes('Zip'))
})

test('rupees with lakh, and an ad budget is kept apart from the spend limit', () => {
  const f = extractFields('ad budget ₹2 lakh, spend limit $3')
  assert.deepEqual(f.adBudget, { amount: 200000, currency: 'INR' })
  assert.equal(f.spendLimit, 3)
})

test('Kenyan shillings', () => {
  assert.deepEqual(findMoney('KSh 2,500 for ads').map(({ amount, currency }) => ({ amount, currency })), [{ amount: 2500, currency: 'KES' }])
  const f = extractFields('Nairobi boda riders, campaign budget KSh 50,000')
  assert.deepEqual(f.adBudget, { amount: 50000, currency: 'KES' })
  assert.equal(f.country, 'Kenya')
})

test('Philippine pesos and a price', () => {
  const f = extractFields('a skincare serum for students in Manila, ₱499 a month, ads budget ₱15k')
  assert.equal(f.country, 'Philippines')
  assert.equal(f.price, '₱499 a month')
  assert.deepEqual(f.adBudget, { amount: 15000, currency: 'PHP' })
})

test('euros written after the number, with a European thousands dot', () => {
  assert.deepEqual(findMoney('1.500 € Werbebudget').map(({ amount, currency }) => [amount, currency]), [[1500, 'EUR']])
  assert.deepEqual(findMoney('€20 cap').map(({ amount, currency }) => [amount, currency]), [[20, 'EUR']])
  assert.deepEqual(findMoney('20 euros').map(({ amount, currency }) => [amount, currency]), [[20, 'EUR']])
})

test('dollar amounts over 100 count as an ad budget', () => {
  const f = extractFields('budget $2,000')
  assert.deepEqual(f.adBudget, { amount: 2000, currency: 'USD' })
  assert.equal(f.spendLimit, undefined)
})

test('native place names: München, नेपाल, 東京, São Paulo, Türkiye', () => {
  assert.equal(findPlaces('Läufer in München')[0].country, 'Germany')
  assert.equal(findPlaces('नेपाल का युवा')[0].country, 'Nepal')
  assert.equal(findPlaces('東京の会社員')[0].country, 'Japan')
  assert.deepEqual(findPlaces('mães em São Paulo').map((p) => [p.country, p.city]), [['Brazil', 'São Paulo']])
  assert.equal(findPlaces('genç anneler Türkiye')[0].country, 'Turkey')
})

test('short names that are also words need their capitals', () => {
  assert.equal(findPlaces('tell us more').length, 0)
  assert.equal(findPlaces('roast turkey recipes').length, 0)
  assert.equal(findPlaces('students in the US')[0].country, 'United States')
})

test('language and smart defaults follow the country', () => {
  const f = extractFields('young mums in Madrid, ads in Spanish')
  assert.equal(f.country, 'Spain')
  assert.equal(f.language, 'Spanish')
  assert.equal(defaultLanguage('Germany'), 'German')
  assert.equal(defaultCurrency('Kenya'), 'KES')
  const { form: next } = applyFill(form(), extractFields('freelancers in Berlin'))
  assert.equal(next.language, 'German')
  assert.equal(next.currency, 'EUR')
  const chosen = applyFill({ ...form(), language: 'English', auto: { language: false, currency: true } }, extractFields('freelancers in Berlin'))
  assert.equal(chosen.form.language, 'English')
})

test('people counts and channels', () => {
  const f = extractFields('use 40 people on TikTok')
  assert.equal(f.people, 40)
  assert.equal(f.platform, 'tiktok')
  assert.equal(extractFields('a panel of 12').people, 12)
  assert.equal(extractFields('post it on IG').platform, 'instagram')
  assert.equal(applyFill(form(), { people: 500 }).form.people, 60)
})

test('links: full, www, with a path, and never an email address', () => {
  assert.equal(findUrls('see https://shop.example.com/pricing?x=1.')[0].url, 'https://shop.example.com/pricing?x=1')
  assert.equal(findUrls('www.dabbabox.in')[0].url, 'https://www.dabbabox.in')
  assert.equal(findUrls('mail hello@fitloop.app').length, 0)
  assert.equal(findUrls('e.g. this').length, 0)
  assert.equal(nameFromHost('get-pocket-coach.co.uk'), 'Get Pocket Coach')
})

test('decision type from the words used', () => {
  assert.equal(extractFields('two subject lines for our newsletter').recipe, 'email')
  assert.equal(extractFields('is our landing page clear').recipe, 'landing')
  assert.equal(extractFields('job posting for a barista').recipe, 'job')
  assert.equal(extractFields('which headline works').recipe, 'ads')
})

test('a single quoted idea fills the next empty version, and extra ideas past four are reported', () => {
  const one = applyFill(form(), extractFields('add "Run with friends"'))
  assert.deepEqual(one.form.variants.map((v) => v.text), ['Run with friends', ''])
  const five = applyFill(form(), extractFields('"a" "bb" "cc" "dd" "ee"'.replace(/"(\w+)"/g, '"idea $1"')))
  assert.equal(five.form.variants.length, 4)
  assert.equal(five.dropped, 1)
})

test('what cannot be placed comes back as unplaced', () => {
  const f = extractFields('the mascot is a purple fox and the onboarding takes ages')
  assert.ok(f.unplaced && f.unplaced.includes('purple fox'))
  assert.equal(extractFields('budget $5').unplaced, undefined)
})

test('very long text is cut, not crashed on', () => {
  const f = extractFields(`${'word '.repeat(5000)} budget $4`)
  assert.equal(typeof f, 'object')
})

test('questions go to the chat', () => {
  assert.ok(isQuestion('how much will this cost?'))
  assert.ok(isQuestion('what does SSR mean'))
  assert.ok(!isQuestion('runners in Pune, budget $5'))
})

test('the agent card is answered from typed text', () => {
  const fields = [
    { name: 'audience', label: 'Who are the buyers?', type: 'text', required: true },
    { name: 'country', label: 'Country', type: 'text', required: true },
    { name: 'messages', label: 'Messages to compare', type: 'list', required: true },
    { name: 'platform', label: 'Channel', type: 'select', options: [{ value: 'tiktok', label: 'TikTok' }, { value: 'instagram', label: 'Instagram' }] }
  ]
  const { values, changed } = fillFields(fields, 'nurses in Lagos, test "Sleep after night shifts" vs "Rest that fits your rota", on TikTok', {})
  assert.equal(values.country, 'Lagos, Nigeria')
  assert.equal(values.audience, 'Nurses')
  assert.equal(values.messages, 'Sleep after night shifts\nRest that fits your rota')
  assert.equal(values.platform, 'tiktok')
  assert.equal(changed.length, 4)
})

test('a card with one open field takes the message as the answer', () => {
  const { values } = fillFields([{ name: 'goal', label: 'What should the test decide?', type: 'textarea', required: true }], 'Whether to lead with price or speed')
  assert.equal(values.goal, 'Whether to lead with price or speed')
})

test('a card field named in a "label: value" line', () => {
  const { values } = fillFields([{ name: 'segment', label: 'Segment', type: 'text' }, { name: 'n', label: 'People', type: 'number' }], 'segment: gym owners\npeople: 24')
  assert.deepEqual(values, { segment: 'gym owners', n: 24 })
})

test('German: audience, language and a euro budget', () => {
  const f = extractFields('Läufer in München, Anzeigen auf Deutsch, Budget 20€')
  assert.equal(f.audience, 'Läufer')
  assert.equal(f.language, 'German')
  assert.deepEqual([f.country, f.region], ['Germany', 'München'])
  assert.deepEqual(f.adBudget, { amount: 20, currency: 'EUR' })
})

test('an idea can contain a comma, and a colon before the ideas is dropped', () => {
  assert.deepEqual(extractFields('compare our pricing page headlines: Save 2 hours a week vs Your inbox, finally quiet').variants,
    ['Save 2 hours a week', 'Your inbox, finally quiet'])
  assert.deepEqual(extractFields('test A day vs B night, budget $5').variants, ['A day', 'B night'])
})

test('a full sentence with Kenyan detail and a people count', () => {
  const f = extractFields('We make a budgeting app for students in Nairobi. Try "Track every shilling" vs "Stop running out before payday". 30 people, instagram')
  assert.equal(f.product, 'A budgeting app for students')
  assert.equal(f.audience, 'Students')
  assert.deepEqual([f.country, f.region, f.people, f.platform], ['Kenya', 'Nairobi', 30, 'instagram'])
})
