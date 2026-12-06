// Turns an answer's markdown into plain text for the chat's live region.
// Only markup marks are removed; brackets, parentheses and underscores inside words stay.
export function spokenAnswer(content, limit = 160) {
  const text = String(content)
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\*\*|__|~~|`|\*|\|/g, '')
    .replace(/^\s{0,3}#{1,6}\s+|^\s*>\s?/gm, '')
    .replace(/\s+/g, ' ')
    .trim()
  return text.length > limit ? `${text.slice(0, limit - 3)}…` : text
}
