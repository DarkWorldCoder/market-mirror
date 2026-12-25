// The docked browser panel: snapshot history per chat, viewports, the remembered panel width, and the client for
// browser preview readiness and its in-app install. Pure functions only (no Vue), so node --test can load it.
// Snapshots are read-only images taken by the server; "navigating" always means taking a new snapshot of a URL.

export const VIEWPORTS = Object.freeze([
  { id: 'desktop', label: 'Desktop', width: 1280 },
  { id: 'tablet', label: 'Tablet', width: 820 },
  { id: 'phone', label: 'Phone', width: 390 },
])
export const DEFAULT_VIEWPORT = 'desktop'
export const WIDTH_KEY = 'mm-browser-panel-width'
export const DEFAULT_WIDTH = 480
export const MIN_WIDTH = 320
export const MAX_WIDTH = 960
export const NARROW_BREAKPOINT = 1024
export const MAX_HISTORY = 50

const MISSING = /browser support is not installed|install the backend browser extra/i
const IMAGE_PATH = /^\/api\/workspace\/browser\/br_[a-f0-9]{24}\/image(?:\?frame=[01])?$/

export function isBrowserMissing(message) {
  return typeof message === 'string' && MISSING.test(message)
}

export function viewportOf(id) {
  return VIEWPORTS.find(v => v.id === id) || VIEWPORTS[0]
}

// A typed address: adds https:// when there is no scheme; only http(s) without a username or password.
export function normalizeUrl(input) {
  const text = typeof input === 'string' ? input.trim() : ''
  if (!text) throw new Error('Type a web address, for example example.com.')
  if (text.length > 2048) throw new Error('Use a web address of at most 2,048 characters.')
  const withScheme = /^[a-z][a-z0-9+.-]*:/i.test(text) ? text : `https://${text}`
  let url
  try { url = new URL(withScheme) } catch { throw new Error('That does not look like a web address.') }
  if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Only http and https pages can be previewed.')
  if (url.username || url.password) throw new Error('Remove the username or password from the address.')
  if (!url.hostname.includes('.') && url.hostname !== 'localhost') throw new Error('Type a full web address, for example example.com.')
  return url.href
}

export function displayUrl(href) {
  try {
    const url = new URL(href)
    return `${url.hostname.replace(/^www\./, '')}${url.pathname === '/' ? '' : url.pathname}${url.search}`
  } catch { return String(href || '') }
}

// The parts of an observation the panel keeps: no page text, only what is shown.
export function entryFromObservation(observation, viewport) {
  if (!observation || typeof observation !== 'object') return null
  const frames = (Array.isArray(observation.screenshots) && observation.screenshots.length
    ? observation.screenshots : [{ label: 'Page snapshot', url: observation.screenshot }])
    .filter(frame => frame && IMAGE_PATH.test(frame.url || ''))
    .map(frame => ({ label: String(frame.label || 'Page snapshot'), url: frame.url }))
  const links = (Array.isArray(observation.links) ? observation.links : [])
    .map(link => ({ text: typeof link?.text === 'string' ? link.text.trim().slice(0, 160) : '', url: safeHttp(link?.url) }))
    .filter(link => link.url)
  return {
    id: String(observation.session_id || ''),
    url: safeHttp(observation.url) || '',
    title: typeof observation.title === 'string' ? observation.title.slice(0, 300) : '',
    viewport: VIEWPORTS.some(v => v.id === (viewport || observation.viewport)) ? (viewport || observation.viewport) : DEFAULT_VIEWPORT,
    frames,
    links,
    status: observation.status_code ?? null,
    createdAt: observation.created_at ?? null,
  }
}

function safeHttp(value) {
  try {
    const url = new URL(value)
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : ''
  } catch { return '' }
}

export function safeImagePath(path) {
  return IMAGE_PATH.test(path || '') ? path : ''
}

// ------------------------------------------------------------------------------------------------- history
// {entries, index}: index points at the shown entry, -1 when empty. Every function returns a new state.

export function emptyHistory() { return { entries: [], index: -1 } }

export function historyFrom(entries) {
  const kept = (entries || []).filter(Boolean).slice(-MAX_HISTORY)
  return { entries: kept, index: kept.length - 1 }
}

export function current(state) { return state.index >= 0 ? state.entries[state.index] || null : null }
export function canBack(state) { return state.index > 0 }
export function canForward(state) { return state.index >= 0 && state.index < state.entries.length - 1 }

export function push(state, entry) {
  if (!entry) return state
  const kept = state.entries.slice(0, state.index + 1)
  if (kept.at(-1)?.id && kept.at(-1).id === entry.id) return { entries: kept, index: kept.length - 1 }
  const entries = [...kept, entry].slice(-MAX_HISTORY)
  return { entries, index: entries.length - 1 }
}

export function replace(state, entry) {
  if (!entry) return state
  if (state.index < 0) return push(state, entry)
  const entries = state.entries.slice()
  entries[state.index] = entry
  return { entries, index: state.index }
}

export function back(state) { return canBack(state) ? { ...state, index: state.index - 1 } : state }
export function forward(state) { return canForward(state) ? { ...state, index: state.index + 1 } : state }

// New captures arriving in the chat: the ones the history has not seen yet, oldest first.
export function newCaptures(state, observations) {
  const seen = new Set(state.entries.map(entry => entry.id))
  return (observations || []).filter(item => item?.session_id && !seen.has(String(item.session_id)))
}

// ------------------------------------------------------------------------------------------------- width

function maxWidth(viewportWidth) {
  return Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round((viewportWidth || 1440) * 0.7)))
}

export function clampWidth(width, viewportWidth = 1440) {
  const value = Number.isFinite(Number(width)) ? Math.round(Number(width)) : DEFAULT_WIDTH
  return Math.min(maxWidth(viewportWidth), Math.max(MIN_WIDTH, value))
}

export function widthBounds(viewportWidth = 1440) {
  return { min: MIN_WIDTH, max: maxWidth(viewportWidth) }
}

export function loadWidth(storage, viewportWidth) {
  let saved = null
  try { saved = storage?.getItem(WIDTH_KEY) } catch { saved = null }
  return clampWidth(saved === null || saved === '' ? DEFAULT_WIDTH : saved, viewportWidth)
}

export function saveWidth(storage, width, viewportWidth) {
  const value = clampWidth(width, viewportWidth)
  try { storage?.setItem(WIDTH_KEY, String(value)) } catch { /* private mode or blocked storage: keep it for this page only */ }
  return value
}

// Keyboard on the divider: arrows move by 16 px (64 with Shift); Home and End jump to the bounds.
// The panel sits on the right, so ArrowLeft (or ArrowUp) makes it wider, as aria-valuenow is its width.
export function keyWidth(width, key, shift, viewportWidth) {
  const step = shift ? 64 : 16
  const { min, max } = widthBounds(viewportWidth)
  if (key === 'ArrowLeft' || key === 'ArrowUp') return clampWidth(width + step, viewportWidth)
  if (key === 'ArrowRight' || key === 'ArrowDown') return clampWidth(width - step, viewportWidth)
  if (key === 'Home') return min
  if (key === 'End') return max
  return null
}

// ------------------------------------------------------------------------------------------------- server

export function browserClient(request) {
  return {
    status: (refresh = false) => request(`/api/workspace/browser/support${refresh ? '?refresh=1' : ''}`),
    install: () => request('/api/workspace/browser/support/install', { method: 'POST', body: { confirm: true } }),
    progress: jobId => request(`/api/workspace/browser/support/install/${encodeURIComponent(jobId)}`),
    cancel: jobId => request(`/api/workspace/browser/support/install/${encodeURIComponent(jobId)}/cancel`, { method: 'POST', body: {} }),
    observe: (url, viewport, signal) => request('/api/workspace/browser/observe', {
      method: 'POST', body: { url, viewport: viewportOf(viewport).id }, signal,
    }),
  }
}

export function downloadText(mb) {
  const value = Number(mb) || 0
  if (value <= 0) return 'a small download'
  return value >= 100 ? `about ${Math.round(value / 50) * 50} MB` : `about ${Math.max(10, Math.round(value / 5) * 5)} MB`
}

export const INSTALL_DONE = new Set(['succeeded', 'failed', 'cancelled'])

// What the install card does once the install succeeds. In chat it offers "Try the page again", because resending a
// chat message can call a model; the browser panel retakes its own snapshot at once, which never does.
export function afterInstall(autoRetry) {
  return autoRetry ? 'retry' : 'offer'
}
