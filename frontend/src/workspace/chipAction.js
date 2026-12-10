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

// The rules below only fire on narrow phrasings where the user plainly has to supply something; anything else an
// agent suggests is a request the agent can act on, so it is sent ("Use the landing page", "Compare two segments",
// "Compare the pricing of both runs" all send).
// "Here's my product link", "Paste our website", "My landing page URL": the user hands over a link
const LINK = /\b(link|url|website|web site|site|landing page|web page)$/i
const OFFER = /^(?:here'?s|here is|this is|i'?ll (?:share|paste|send)|let me (?:share|paste|send)) (?:my|our)\b|^(?:paste|share) (?:my|our|the)\b|^(?:my|our)\b/i
// "Compare two ad headlines": two things only the user can write (not runs, segments or audiences the app has)
const COMPARE_TWO = /^compare (?:two|2) (.+)$/i
const SUPPLIED = /^(?:ad |email |)(?:headlines?|ads?|ad copy|copies|messages?|taglines?|slogans?|subject lines?|emails?|captions?|names?|ideas?|offers?|versions?|drafts?|landing pages?|creatives?|images?|videos?|hooks?|posts?|prices?|price points?|pitches?|calls to action|ctas?)$/i
// "Test a price point", "Try a different price": a price the user has not given yet
const PRICE = /^(?:test|try|check) (?:a|another|a new|a different|a cheaper|a higher|a lower|one more) (?:price|price point)$/i
// "Here's my product", "Describe my audience": the user describes their own product or buyers
const ABOUT_ME = /^(?:here'?s|here is|this is|describe|let me describe|i'?ll describe) (?:my|our) (?:[\w-]+ )?(?:product|offer|audience|brand|idea|company|business|app|service)s?$/i

/**
 * The composer text for a chip that needs input, or '' when the text is a complete request. Pure; the tests list
 * the phrasings, including agent suggestions that must stay complete requests.
 */
export function needsInput(text) {
  const t = str(text).trim()
  if (!t) return ''
  if (placeholderRange(t)) return t
  const b = bare(t)
  if (LINK.test(b) && OFFER.test(b)) return `${b}: <paste your link>`
  const two = COMPARE_TWO.exec(b)
  if (two && SUPPLIED.test(two[1].trim())) {
    const one = singular(two[1].trim())
    return `Compare these two ${two[1].trim()}:\nA: <first ${one}>\nB: <second ${one}>`
  }
  if (PRICE.test(b)) return `${b}: <price, for example $9 a month>`
  if (ABOUT_ME.test(b)) return `${b}: <describe it in a sentence or two>`
  // an unfinished prompt: it ends with a colon, an ellipsis or a space ("Research buyer feedback for ")
  if (/[:…]$|\.\.\.$/.test(t) || /\s$/.test(str(text))) return str(text).replace(/(\.\.\.|…)$/, '').replace(/\s+$/, ' ').replace(/:$/, ': ')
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
