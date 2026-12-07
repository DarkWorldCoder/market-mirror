// Links to a saved run, kept apart from router/index.js so components and unit tests can import them without
// creating the router (which loads the account on import).

// One way to open a saved run: as a card in the chat (docs/WORKSPACE_DESIGN.md).
// The full run page is only for the card's "Open full page" action (runPageLink).
export function runLink(name, show = 'reports') {
  return { path: '/', query: { run: String(name || ''), show: String(show || 'reports') } }
}
export function runPageLink(name) {
  return `/workspace/runs/${encodeURIComponent(String(name || ''))}`
}
