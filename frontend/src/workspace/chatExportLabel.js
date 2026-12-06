// Speaker label for a chat message in a Markdown export.
// Teammates' messages keep their email; team notes carry the note marker.
export function chatExportLabel(m, accountId) {
  const isOwn = !m.author || m.author.id === accountId
  const speaker = m.role === 'user' && !isOwn ? m.author?.email || 'Teammate' : m.role === 'user' ? 'You' : 'MarketMirror'
  return m.kind === 'comment' ? `${speaker} · Team note` : speaker
}

export function escapeMarkdownLabel(label) {
  return String(label).replace(/([\\`*_{}\[\]()#+\-.!|&>~])/g, '\\$1')
}
