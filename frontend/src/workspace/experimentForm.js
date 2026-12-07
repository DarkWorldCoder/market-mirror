// The chat's step form for a new comparison: decision, product, audience, ideas, size, review.
// Field rules mirror /api/workflows (backend/app/services/workflows.py normalize + validate_ready).
import { LIMITS, PLATFORMS, isWebUrl } from './setupFields.js'
import { MAX_IDEAS, MIN_IDEAS, blankIdea } from './formFill.js'

// Shown before /api/workflows/meta answers; the backend list replaces it (same ids).
export const RECIPES = [
  ['ads', 'Ads or headlines', 'Which idea is clearer?'],
  ['landing', 'Landing-page clarity', 'Do people understand what I sell?'],
  ['email', 'Email subject and CTA', 'Which email communicates the offer?'],
  ['regional', 'Regional messaging', 'Does the wording make sense in this market?'],
  ['saas', 'SaaS trial offer', 'Is the billing or card requirement confusing?'],
  ['ecommerce', 'Ecommerce offer', 'Is shipping, price or returns causing hesitation?'],
  ['concept', 'Product or pack concept', 'Which idea would people buy?'],
  ['committee', 'B2B buying committee', 'What might the team question?'],
  ['statement', 'Announcement or crisis statement', 'Which wording keeps more trust?'],
  ['job', 'Job posting', 'Would the right people apply?'],
  ['appeal', 'Fundraising appeal', 'Which appeal moves people to give?']
].map(([id, name, question]) => ({ id, name, question, hint: '' }))

export const TOP_PICKS = ['ads', 'landing', 'email', 'concept']
export const GROUPS = {
  ads: 'Ads, pages and emails', landing: 'Ads, pages and emails', email: 'Ads, pages and emails', regional: 'Ads, pages and emails',
  saas: 'Offers, products and sales', ecommerce: 'Offers, products and sales', concept: 'Offers, products and sales', committee: 'Offers, products and sales',
  statement: 'Announcements, hiring and fundraising', job: 'Announcements, hiring and fundraising', appeal: 'Announcements, hiring and fundraising'
}
export const STEPS = [
  { id: 'decision', title: 'What are you deciding?' },
  { id: 'product', title: 'Product' },
  { id: 'audience', title: 'Audience' },
  { id: 'ideas', title: 'Ideas to compare' },
  { id: 'size', title: 'Budget and size' },
  { id: 'review', title: 'Review and approve' }
]
export const PEOPLE_SIZES = [8, 20, 40, 60]
// The same claim words the backend asks a source for.
const CLAIM = /real (?:people|results)|testimonial|\b\d[\d,.+]*\s*(?:happy |paying |active )?(?:customers|users|teams|businesses)|trusted by|guarantee|cancel any\s*time|no commitment/i

export function emptyForm(recipe = '') {
  return {
    recipe, name: '', source_url: '', product: '', facts: '', audience: '', country: '', region: '', language: 'English',
    platform: 'instagram', variants: [blankIdea(0), blankIdea(1)], people: 20, spend_limit: null, ad_budget: null,
    currency: 'USD', claim_evidence: '', auto: { language: true, currency: true }
  }
}

export function groupRecipes(recipes) {
  const groups = []
  for (const r of recipes) {
    const name = GROUPS[r.id] || 'More comparisons'
    let g = groups.find((x) => x.name === name)
    if (!g) groups.push((g = { name, recipes: [] }))
    g.recipes.push(r)
  }
  return groups
}

// search by words in the name or the question, all words must match
export function filterRecipes(recipes, query) {
  const words = String(query || '').toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return recipes
  return recipes.filter((r) => words.every((w) => `${r.name} ${r.question} ${r.id}`.toLowerCase().includes(w)))
}

const blank = (v) => !String(v ?? '').trim()
const tooLong = (v, max) => String(v ?? '').length > max
export const needsFacts = (recipe) => recipe === 'saas' || recipe === 'ecommerce'
export const hasClaim = (form) => (form.variants || []).some((v) => CLAIM.test(v.text || ''))

export function stepErrors(step, form) {
  const e = {}
  if (step === 'decision') {
    if (!form.recipe) e.recipe = 'Pick what you are deciding.'
  } else if (step === 'product') {
    if (blank(form.name)) e.name = 'Add the product or business name.'
    else if (tooLong(form.name, LIMITS.name)) e.name = `Keep the name under ${LIMITS.name} characters.`
    if (!blank(form.source_url) && !isWebUrl(form.source_url)) e.source_url = 'Enter a full web address, like https://your-product.com'
    if (blank(form.product)) e.product = 'Say in one line what it is and who it is for.'
    else if (tooLong(form.product, LIMITS.product)) e.product = `Keep this under ${LIMITS.product} characters.`
    if (needsFacts(form.recipe) && blank(form.facts)) e.facts = form.recipe === 'saas' ? 'Add the real trial and billing terms.' : 'Add the real shipping, price and returns terms.'
    else if (tooLong(form.facts, LIMITS.facts)) e.facts = `Keep the details under ${LIMITS.facts} characters.`
  } else if (step === 'audience') {
    if (blank(form.audience)) e.audience = 'Describe who should consider this.'
    else if (tooLong(form.audience, LIMITS.audience - 130)) e.audience = 'Keep this under 1,350 characters.'
    if (blank(form.country)) e.country = 'Add a country or market.'
    else if (tooLong(form.country, LIMITS.country)) e.country = 'Keep this under 120 characters.'
    if (blank(form.language)) e.language = 'Add a language.'
    if (!PLATFORMS.some((p) => p.id === form.platform)) e.platform = 'Choose a channel.'
  } else if (step === 'ideas') {
    const list = form.variants || []
    if (list.length < MIN_IDEAS) e.variants = `Add at least ${MIN_IDEAS} ideas.`
    if (list.length > MAX_IDEAS) e.variants = `Compare at most ${MAX_IDEAS} ideas.`
    const seen = new Map()
    list.forEach((v, i) => {
      if (blank(v.label)) e[`label${i}`] = 'Give this idea a short name.'
      if (blank(v.text)) e[`text${i}`] = 'Write this idea, or remove it.'
      else if (tooLong(v.text, LIMITS.text)) e[`text${i}`] = `Keep this under ${LIMITS.text.toLocaleString('en')} characters.`
      else {
        const key = v.text.trim().toLowerCase()
        if (seen.has(key)) e[`text${i}`] = `Same as ${list[seen.get(key)].label || 'another idea'}. Change one of them.`
        else seen.set(key, i)
      }
    })
    if (hasClaim(form) && blank(form.claim_evidence)) e.claim_evidence = 'Add the source for this claim, or reword the idea.'
  } else if (step === 'size') {
    const n = form.people
    if (n === '' || n == null || !Number.isInteger(Number(n))) e.people = `Enter a whole number from ${LIMITS.peopleMin} to ${LIMITS.peopleMax}.`
    else if (Number(n) < LIMITS.peopleMin || Number(n) > LIMITS.peopleMax) e.people = `Choose between ${LIMITS.peopleMin} and ${LIMITS.peopleMax} people.`
    const s = form.spend_limit
    if (s !== '' && s != null && (!Number.isFinite(Number(s)) || Number(s) < 0.05 || Number(s) > 50)) e.spend_limit = 'Enter between $0.05 and $50, or leave it empty.'
    const b = form.ad_budget
    if (b !== '' && b != null && (!Number.isFinite(Number(b)) || Number(b) < 0)) e.ad_budget = 'Enter 0 or more, or leave it empty.'
    else if (Number(b) > LIMITS.budgetMax) e.ad_budget = 'That budget is too large.'
  }
  return e
}

export function allErrors(form) {
  return Object.fromEntries(STEPS.slice(0, -1).map((s) => [s.id, stepErrors(s.id, form)]))
}
export const stepDone = (step, form) => !Object.keys(stepErrors(step, form)).length
export function firstOpenStep(form) {
  return STEPS.find((s) => s.id !== 'review' && !stepDone(s.id, form))?.id || 'review'
}

const short = (s, n = 40) => { const t = String(s || '').trim().replace(/\s+/g, ' '); return t.length > n ? `${t.slice(0, n - 1)}…` : t }
const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, '') } catch { return '' } }
export function money(amount, currency = 'USD') {
  if (amount === '' || amount == null || !Number.isFinite(Number(amount))) return ''
  try { return new Intl.NumberFormat('en', { style: 'currency', currency, maximumFractionDigits: Number(amount) % 1 ? 2 : 0 }).format(Number(amount)) } catch { return `${currency} ${amount}` }
}

// One line per step, shown when the step is collapsed.
export function stepSummary(step, form, recipes = RECIPES) {
  if (step === 'decision') return recipes.find((r) => r.id === form.recipe)?.name || ''
  if (step === 'product') return [form.name, host(form.source_url), short(form.product, 60)].filter(Boolean).join(' · ')
  if (step === 'audience') return [short(form.audience, 40), [form.region, form.country].filter(Boolean).join(', '), form.language, PLATFORMS.find((p) => p.id === form.platform)?.label].filter(Boolean).join(' · ')
  if (step === 'ideas') {
    const filled = (form.variants || []).filter((v) => !blank(v.text))
    return filled.length ? `${filled.length} ideas: ${filled.map((v) => `“${short(v.text, 28)}”`).join(', ')}` : ''
  }
  if (step === 'size') return [`${form.people} people`, form.spend_limit ? `spend limit ${money(form.spend_limit)}` : '', form.ad_budget ? `ad budget ${money(form.ad_budget, form.currency)}` : ''].filter(Boolean).join(' · ')
  return ''
}

// The saved workflow keeps the city inside the audience text.
export function toWorkflowInputs(form) {
  const audience = String(form.audience || '').trim()
  const region = String(form.region || '').trim()
  return {
    recipe: form.recipe || 'ads', name: form.name.trim(), product: form.product.trim(), facts: String(form.facts || '').trim(),
    source_url: String(form.source_url || '').trim(), audience: region && !audience.toLowerCase().includes(region.toLowerCase()) ? `${audience} in ${region}` : audience,
    country: form.country.trim(), language: form.language.trim() || 'English', platform: form.platform, people: Number(form.people),
    seed: 7, seeds: 1, ad_budget: form.ad_budget === '' || form.ad_budget == null ? null : Number(form.ad_budget),
    currency: form.currency || 'USD', claim_evidence: String(form.claim_evidence || '').trim(),
    // the server holds this limit for both approvals (preparing people and comparing the ideas)
    max_spend_usd: form.spend_limit === '' || form.spend_limit == null ? null : Number(form.spend_limit),
    variants: form.variants.map((v, i) => ({ id: `v${i + 1}`, label: v.label.trim(), text: v.text.trim() }))
  }
}

export function fromWorkflowInputs(inputs = {}) {
  const f = emptyForm(inputs.recipe || '')
  for (const key of ['name', 'source_url', 'product', 'facts', 'audience', 'country', 'language', 'platform', 'people', 'ad_budget', 'currency', 'claim_evidence']) {
    if (inputs[key] !== undefined && inputs[key] !== null) f[key] = inputs[key]
  }
  if (inputs.max_spend_usd != null) f.spend_limit = inputs.max_spend_usd
  if (Array.isArray(inputs.variants) && inputs.variants.length) f.variants = inputs.variants.map((v, i) => ({ ...blankIdea(i), ...v, id: `v${i + 1}` }))
  f.auto = { language: false, currency: false }
  return f
}

// The model-call limit to approve. The server already lowers its suggestion to what the spend limit leaves
// (spend_cap_calls) and clamps whatever is sent, so this only mirrors it for an older backend.
export function callLimitFor(quote, spendLimit) {
  if (!quote) return null
  const suggested = quote.suggested_call_limit
  const cap = quote.spend_cap_calls ?? (spendLimit === '' || spendLimit == null || !quote.usd_per_call ? null : Math.floor(Number(spendLimit) / quote.usd_per_call))
  if (cap == null) return suggested
  return Math.max(quote.calls_used + 1, Math.min(1000, suggested, cap))
}
// True when the limit cannot finish the whole comparison (preparing the people and comparing the ideas): it would stop
// partway, and finishing would mean preparing the people again.
export function spendTooLow(quote, spendLimit) {
  if (!quote) return false
  if (quote.spend_limit_reached || quote.spend_enough === false) return true
  const cap = quote.spend_cap_calls ?? (spendLimit === '' || spendLimit == null || !quote.usd_per_call ? null : Math.floor(Number(spendLimit) / quote.usd_per_call))
  return cap != null && cap < quote.estimated_calls + (quote.later_calls || 0)
}

// Save the comparison before showing its cost. Only a draft that no longer exists (404) is saved again as a new one;
// a comparison that already started (409) is reported, and any other failure is thrown, so a glitch never leaves a
// second, separately approved draft behind. Returns { record } or { alreadyRan: true }.
export async function saveWorkflow(call, id, inputs) {
  if (id) {
    try { return { record: await call(`/api/workflows/${id}`, { method: 'PUT', body: { inputs } }) } } catch (e) {
      if (e?.status === 409) return { alreadyRan: true }
      if (e?.status !== 404) throw e
    }
  }
  return { record: await call('/api/workflows', { method: 'POST', body: { inputs } }) }
}

// ---- drafts, one per chat message, in this browser only ------------------------------------------------------
const PREFIX = 'marketmirror-chat-form:'
export const draftKey = (chatId, messageId) => `${PREFIX}${chatId || 'new'}:${messageId || 'form'}`
export function loadDraft(key, storage = globalThis.localStorage) {
  try {
    const raw = storage?.getItem(key)
    if (!raw) return null
    const value = JSON.parse(raw)
    return value && typeof value === 'object' && value.form ? value : null
  } catch { return null }
}
export function saveDraft(key, value, storage = globalThis.localStorage) {
  try { storage?.setItem(key, JSON.stringify({ ...value, saved: Date.now() })); return true } catch { return false }
}
export function clearDraft(key, storage = globalThis.localStorage) {
  try { storage?.removeItem(key) } catch { /* nothing saved */ }
}
function draftKeys(storage) {
  try { return Array.from({ length: storage?.length || 0 }, (_, i) => storage.key(i)).filter((k) => k?.startsWith(PREFIX)) } catch { return [] }
}
// A deleted chat takes its form drafts with it.
export function clearChatDrafts(chatId, storage = globalThis.localStorage) {
  if (!chatId) return 0
  const keys = draftKeys(storage).filter((k) => k.startsWith(`${PREFIX}${chatId}:`))
  keys.forEach((k) => clearDraft(k, storage))
  return keys.length
}
// Drafts nobody came back to for a month are dropped, so this browser does not keep them for ever.
export function pruneOldDrafts(days = 30, storage = globalThis.localStorage, now = Date.now()) {
  let removed = 0
  for (const k of draftKeys(storage)) {
    const draft = loadDraft(k, storage)
    if (!draft || !draft.saved || now - draft.saved > days * 864e5) { clearDraft(k, storage); removed++ }
  }
  return removed
}
