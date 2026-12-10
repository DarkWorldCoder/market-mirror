/**
 * Chat navigator: lets anything rendered inside a chat message open things in the chat instead of leaving it.
 *
 * ChatWorkspace.vue calls `provideChatNav(handlers)` once, under the key 'chatNav'. Any component below it calls
 * `useChatNav()` (or `inject('chatNav', null)`):
 *   - inside the chat it gets the navigator object below;
 *   - on a normal page (no provider) it gets `null`, and the component keeps its RouterLink.
 *
 * API (every method is safe to call with bad input: it does nothing and returns false). The boolean says whether the
 * action happened or will happen: a handler that cannot act returns false, so a caller can keep its state (a link
 * falls back to its href, a Compare button keeps its picks). While an answer is on its way the chat keeps the action
 * and runs it when the answer is done, which counts as true.
 *
 *   nav.openRun(run, tab = 'results')  -> boolean
 *       Show a saved run's in-chat card at a tab. `run` is the run folder name. `tab` is a run card tab or a view
 *       name: results, market (audience), people, thinking (buyer responses), activity, feed, landing, brain.
 *   nav.askPerson(run, person)         -> boolean
 *       Fill the chat composer to ask one simulated person a question. Nothing is sent and nothing spends until the
 *       user presses send and approves the one model call. `person` is the persona as the app holds it:
 *       { agent_id | id, name?, segment? }. A person without an id is refused (returns false).
 *   nav.focusGroup(run)                -> boolean
 *       Ask the chat agent for a focus group with this run's people; it shows the cost on an approval card first.
 *   nav.compare(a, b)                  -> boolean
 *       Two saved runs side by side in the chat (free, read from saved files).
 *   nav.draft(text)                    -> boolean
 *       Put text in the composer without sending it.
 *   nav.openExperiments()              -> boolean
 *       The all-experiments overview in the chat (free).
 *
 * Example (AudiencePersonCard.vue):
 *   const nav = useChatNav()
 *   // template: <button v-if="nav" @click="nav.askPerson(run, person)">Ask …</button>
 *   //           <RouterLink v-else :to="askTo">Ask …</RouterLink>
 */
import { inject, provide } from 'vue'

// the plain string key: components on other branches call inject('chatNav') directly
export const CHAT_NAV_KEY = 'chatNav'

const text = (v) => (typeof v === 'string' ? v.trim() : typeof v === 'number' && Number.isFinite(v) ? String(v) : '')

/** A person as the composer needs it ({ id, name, segment }), or null when there is no usable id. */
export function personRef(person) {
  if (!person || typeof person !== 'object') return null
  const id = text(person.agent_id ?? person.id)
  if (!id) return null
  return { id, name: text(person.name), segment: text(person.segment) }
}

/**
 * The navigator from the chat's own handlers. Arguments are checked here once, so the handlers and the components
 * that call the navigator do not each repeat it. Missing handlers make that method a no-op that returns false.
 */
export function chatNavigator(handlers = {}) {
  const h = handlers && typeof handlers === 'object' ? handlers : {}
  const call = (name, ...args) => {
    if (typeof h[name] !== 'function') return false
    return h[name](...args) !== false
  }
  return Object.freeze({
    openRun(run, tab = 'results') {
      const name = text(run)
      return name ? call('openRun', name, text(tab) || 'results') : false
    },
    askPerson(run, person) {
      const name = text(run), who = personRef(person)
      return name && who ? call('askPerson', name, who) : false
    },
    focusGroup(run) {
      const name = text(run)
      return name ? call('focusGroup', name) : false
    },
    compare(a, b) {
      const x = text(a), y = text(b)
      return x && y && x !== y ? call('compare', x, y) : false
    },
    draft(value) {
      return typeof value === 'string' && value.trim() ? call('draft', value) : false
    },
    openExperiments() { return call('openExperiments') }
  })
}

/** Called once by ChatWorkspace.vue with its handlers. Returns the navigator it provided. */
export function provideChatNav(handlers) {
  const nav = chatNavigator(handlers)
  provide(CHAT_NAV_KEY, nav)
  return nav
}

/** The chat navigator when this component renders inside the chat, otherwise null. Call it in setup. */
export function useChatNav() {
  return inject(CHAT_NAV_KEY, null)
}

/** "/workspace/runs/<name>" (an app link, possibly absolute on this origin) -> the run name, or ''. */
export function runFromHref(href, origin = '') {
  const raw = text(href)
  if (!raw) return ''
  let path = raw
  try {
    if (/^[a-z][a-z0-9+.-]*:/i.test(raw)) {
      const u = new URL(raw)
      if (!origin || u.origin !== origin) return ''
      path = u.pathname
    }
  } catch { return '' }
  const m = /^\/workspace\/runs\/([^/?#]+)\/?(?:[?#].*)?$/.exec(path)
  if (!m) return ''
  try { return decodeURIComponent(m[1]) } catch { return '' }
}

/**
 * Where an app link in an answer points, for the chat: { run, tab } for a saved run (/workspace/runs/<name>?tab=..
 * or the chat link /?run=<name>&show=..), { path } for another same-origin path (the caller routes it only when the
 * router knows the page), or null for anything else (another site, a mailto: link, an anchor, the /api/ endpoints).
 */
export function appLinkTarget(href, origin = '') {
  const raw = text(href)
  if (!raw || raw.startsWith('#')) return null
  let url
  try {
    const base = origin || 'http://app.invalid'
    url = new URL(raw, base)
    if (url.origin !== new URL(base).origin) return null
  } catch { return null }
  if (!/^https?:$/.test(url.protocol)) return null
  const runPage = /^\/workspace\/runs\/([^/]+)\/?$/.exec(url.pathname)
  if (runPage) {
    let run = ''
    try { run = decodeURIComponent(runPage[1]) } catch { return null }
    return run ? { run, tab: url.searchParams.get('tab') || 'results' } : null
  }
  if ((url.pathname === '/' || url.pathname === '') && url.searchParams.get('run')) {
    return { run: url.searchParams.get('run'), tab: url.searchParams.get('show') || 'results' }
  }
  // the API (downloads, health) is for the browser, never the router
  if (url.pathname === '/api' || url.pathname.startsWith('/api/')) return null
  return { path: url.pathname + url.search + url.hash }
}
