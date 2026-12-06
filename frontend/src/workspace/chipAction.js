/**
 * What a suggestion chip does when it is clicked. Every chip source uses this: the chat home starters, the chat
 * agent's reply chips, the run card's next-step chips, featureCatalog prompts and the advisor's follow-up chips.
 *
 * A chip is a plain string (the agent's suggestions) or an object:
 *   { label, prompt?, behavior?: 'fill' | 'send' }
 *
 *   behavior 'send'  the chip is a complete request ("Show the objections"): send it at once.
 *   behavior 'fill'  the chip needs more from the user (a link, the product, the two ideas, a price): put the text in
 *                    the composer and do not send. A placeholder in angle brackets ("<paste your link>") is selected
 *                    so typing replaces it; without one the cursor goes to the end.
 *   no behavior      decided from the text by needsInput() below.
 *
 * chipAction(chip) -> { behavior: 'fill' | 'send', text, select: [start, end] }
 *   `select` is the composer selection after filling (a placeholder, or the cursor at the end).
 *
 * Usage:
 *   const a = chipAction(chip)
 *   if (a.behavior === 'send') send(a.text)
 *   else { composer.setValue(a.text); composer.place(a.select) }
 */

export const FILL = 'fill'
export const SEND = 'send'

const str = (v) => (typeof v === 'string' ? v : v == null ? '' : String(v))
const PLACEHOLDER = /<[^<>\n]{1,60}>/

/** [start, end] of the first <placeholder> in the text, or null. */
export function placeholderRange(text) {
  const m = PLACEHOLDER.exec(str(text))
  return m ? [m.index, m.index + m[0].length] : null
}

const bare = (s) => str(s).trim().replace(/[.!?…:]+$/, '').replace(/\.\.\.$/, '').trim()
const singular = (s) => s.replace(/ies$/i, 'y').replace(/(ss)$/i, '$1').replace(/s$/i, '')

// "Here's my product link", "Share my website", "Paste the landing page URL"
const LINK = /\b(link|url|website|web site|site|landing page|web page|page)$/i
const OFFER_LINK = /^(here'?s|here is|this is|share|paste|send|use|add|i'?ll (share|paste|send)|let me (share|paste|send))\b/i
// "Compare two ad headlines" (but not "Compare my last two experiments", which the saved runs answer)
const COMPARE_TWO = /^compare (?:two|2) (.+)$/i
const SAVED = /\b(runs?|experiments?|tests?|reports?)\b/i
// "Test a price point", "Try a different price" (with no price in the text)
const PRICE = /\b(price|prices|price point|price points|pricing)\b/i
const PRICE_VERB = /^(test|try|check|compare|set|change|pick|use)\b/i
const HAS_AMOUNT = /\d|[$€£₹¥]/
// "Here's my product", "Tell you about my product", "Describe my audience"
const ABOUT_ME = /^(here'?s|here is|this is|my|our|tell you about|describe|let me describe|share)\b.*\b(my|our|the) (?:[\w-]+ )?(product|offer|audience|brand|idea|ideas|company|business|app|service)s?$/i

/**
 * The composer text a chip that needs input should fill, or '' when the text is already a complete request.
 * Pure and deterministic; the tests list the cases.
 */
export function needsInput(text) {
  const t = str(text).trim()
  if (!t) return ''
  if (placeholderRange(t)) return t
  const b = bare(t)
  if (LINK.test(b) && (OFFER_LINK.test(b) || /^(my|our) /i.test(b))) return `${b}: <paste your link>`
  const two = COMPARE_TWO.exec(b)
  if (two && !SAVED.test(two[1])) {
    const one = singular(two[1].trim())
    return `Compare these two ${two[1].trim()}:\nA: <first ${one}>\nB: <second ${one}>`
  }
  if (PRICE.test(t) && PRICE_VERB.test(t) && !HAS_AMOUNT.test(t)) return `${b}: <price, for example $9 a month>`
  if (ABOUT_ME.test(b) && !/\?$/.test(t)) return `${b}: <describe it in a sentence or two>`
  // an unfinished sentence ("Research buyer feedback for ", "Ask the buyers: ")
  if (/[:…]$|\.\.\.$|\b(for|about|to|with|of|is|are|the|my|a)$/i.test(t) || /\s$/.test(str(text))) return str(text).replace(/(\.\.\.|…)$/, '').replace(/\s+$/, ' ').replace(/:$/, ': ')
  return ''
}

/** What clicking the chip does: { behavior, text, select }. */
export function chipAction(chip) {
  const c = typeof chip === 'string' ? { label: chip } : chip && typeof chip === 'object' ? chip : {}
  const raw = str(c.prompt || c.text || c.label)
  let behavior = c.behavior === FILL || c.behavior === SEND ? c.behavior : ''
  let text = raw.trim()
  if (behavior !== SEND) {
    const filled = needsInput(raw)
    if (filled) { behavior = FILL; text = filled }
    else if (!behavior) behavior = SEND
  }
  if (behavior === SEND) return { behavior, text, select: [text.length, text.length] }
  const range = placeholderRange(text)
  return { behavior, text, select: range || [text.length, text.length] }
}

/** The behaviour alone, for a chip's data: 'fill' or 'send'. */
export const chipBehavior = (chip) => chipAction(chip).behavior
