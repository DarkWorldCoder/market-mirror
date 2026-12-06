// The text a screen reader hears for a new chat message on the run page.
// Only this short line goes into the live region; the full answer (and any
// focus group transcript) stays in normal reading flow.
export function announcementFor(m) {
  if (!m || m.role === 'user') return ''
  const line = String(m.text || '').split('\n')[0].trim()
  const first = (line.match(/^.*?[.!?](?=\s|$)/) || [line])[0]
  const clipped = first.length > 160 ? `${first.slice(0, 157)}…` : first
  const prefix = m.transcript ? 'Answer ready.' : ''
  // a reply with no text (only a chart or artifact) still gets a spoken line
  return [prefix, clipped].filter(Boolean).join(' ') || 'Answer ready.'
}
