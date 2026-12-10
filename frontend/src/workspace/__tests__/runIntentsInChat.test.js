import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { funnelAnswer, localRunIntent, pricingAnswer, RUN_CARD_TABS } from '../runCard.js'
import { localViewIntent } from '../chatViews.js'

const runs = [{ name: 'market3000_mixed', title: 'Fitloop, one 3,000-person market' }]
const summary = {
  marketing: {
    funnel: [['Simulated people', 2999], ['Answered the survey', 2999], ['Would click', 182], ['Would click and start the 7-day free trial', 20]],
    pricing: { acceptable_low: 1.5, acceptable_high: 5.5, optimal: 2.2, by_segment: [{ key: 'India parents', n: 429, cheap: 2, expensive: 4.99, too_expensive: 8 }] }
  }
}

test('every run card tab opens from a plain request, with no model call', () => {
  const want = {
    results: 'show the results', market: 'show the world map', people: 'show the people', thinking: 'show what the buyers said',
    activity: 'show the activity', feed: 'show the social feed', landing: 'show the landing page analysis', brain: 'show the brain response'
  }
  for (const tab of RUN_CARD_TABS.map((t) => t.id)) {
    const text = want[tab]
    const view = localViewIntent(text, { runs })
    const intent = localRunIntent(text)
    assert.ok(view || intent, `${tab}: ${text}`)
  }
})

test('owner examples: objections, who said no, the funnel, pricing and the reports', () => {
  assert.deepEqual(localRunIntent('show the objections'), { kind: 'objections', tab: 'thinking', verdict: 'no' })
  assert.deepEqual(localViewIntent('who said no', { runs }), { view: 'buyer_responses', run: 'market3000_mixed', filters: { verdict: 'no' } })
  for (const t of ['show the funnel', 'Show me the buyer funnel', 'where did people drop off?']) assert.equal(localRunIntent(t)?.kind, 'funnel', t)
  for (const t of ['show the pricing', 'what would people pay?', 'show the price check']) assert.equal(localRunIntent(t)?.kind, 'pricing', t)
  for (const t of ['show the reports', 'list all reports', 'download the report']) assert.equal(localRunIntent(t)?.kind, 'reports', t)
  assert.equal(localRunIntent('why is the funnel so leaky compared to last time'), null)
})

test('funnel and pricing answers read summary.json', () => {
  const f = funnelAnswer(summary)
  assert.match(f, /1\. \*\*Simulated people\*\*: 2,999/)
  assert.match(f, /4\. \*\*Would click and start the 7-day free trial\*\*: 20 \(0\.7% of simulated people\)/)
  assert.match(f, /biggest drop is from \*\*Answered the survey\*\* to \*\*Would click\*\*/)
  assert.match(funnelAnswer({}), /saved no buyer funnel/)
  const p = pricingAnswer(summary)
  assert.match(p, /Acceptable range: \*\*1\.5 to 5\.5\*\*/)
  assert.match(p, /Optimal price: \*\*2\.2\*\*/)
  assert.match(p, /\*\*India parents\*\* \(429 people\): cheap at 2, expensive at 4\.99, too expensive at 8/)
  assert.match(pricingAnswer({ marketing: {} }), /saved no price check/)
})

test('the chat answers these intents with the run card under them', () => {
  const chat = readFileSync(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url), 'utf8')
  assert.match(chat, /intent\.kind === 'funnel' \? `For \*\*\$\{shortTitle\(displayTitle\(runTitle\), 60\)\}\*\*: \$\{funnelAnswer/)
  assert.match(chat, /intent\.kind === 'pricing' \? `For \*\*\$\{shortTitle\(displayTitle\(runTitle\), 60\)\}\*\*: \$\{pricingAnswer/)
  assert.match(chat, /:initial-reports="!!m\.run_card\.reports"/)
})

test('funnel, pricing and reports are about the selected run only; with none, saved reports list the runs', () => {
  for (const t of ['show the funnel', 'what would people pay?', 'show the reports']) assert.equal(localRunIntent(t).needsRun, true, t)
  assert.equal(localRunIntent('show saved reports'), null)
  assert.equal(localRunIntent('show the objections').needsRun, undefined)
  const chat = readFileSync(new URL('../../components/workspace/ChatWorkspace.vue', import.meta.url), 'utf8')
  assert.match(chat, /\(looseIntent && !looseIntent\.needsRun \? props\.runs\[0\]\?\.name \|\| '' : ''\)/)
  assert.match(chat, /intent\.kind === 'funnel' \? \`For \*\*\$\{shortTitle/)
})
