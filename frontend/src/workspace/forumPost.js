const TITLE_MAX = 120

// A forum post reads as a title and a body. The title is the first sentence when
// there is one in the opening 140 characters; otherwise the opening words, and
// the body is the rest, so no text is shown twice.
export function splitForumPost(text, forum) {
  const t = String(text || '').trim()
  if (!forum) return { title: '', body: t }
  if (t.length < 90) return { title: t, body: '' }
  const sentence = t.match(/^(.{20,140}?[.!?])\s+(.*)$/s)
  if (sentence) return { title: sentence[1], body: sentence[2] }
  if (t.length <= TITLE_MAX) return { title: t, body: '' }
  const space = t.lastIndexOf(' ', TITLE_MAX)
  let cut = space >= TITLE_MAX / 2 ? space : TITLE_MAX
  // never split a surrogate pair (an emoji) between the title and the body
  const high = t.charCodeAt(cut - 1)
  if (high >= 0xd800 && high <= 0xdbff) cut -= 1
  return { title: t.slice(0, cut).trimEnd() + '…', body: t.slice(cut).trimStart() }
}
