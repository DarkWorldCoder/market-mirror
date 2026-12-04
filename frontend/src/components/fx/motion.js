// Pure helpers shared by the fx components. No DOM access except through the arguments,
// so node:test can cover them (src/workspace/__tests__/fxMotion.test.js).
import { formatLocale } from '../../workspace/format.js'

export const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)'

/** True when the user asked for less motion. `win` defaults to the browser window; without one, motion stays off. */
export function prefersReducedMotion(win = typeof window === 'undefined' ? undefined : window) {
  if (!win || typeof win.matchMedia !== 'function') return true
  try { return Boolean(win.matchMedia(REDUCED_MOTION_QUERY).matches) } catch { return true }
}

/** Exponential ease out, the curve Magic UI's number ticker settles on. t in [0, 1]. */
export function easeOutExpo(t) {
  if (t <= 0) return 0
  if (t >= 1) return 1
  return 1 - 2 ** (-10 * t)
}

export function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}

/** The ticker value at `elapsed` ms of a `duration` ms run from `from` to `to`. */
export function tickerValue(from, to, elapsed, duration, ease = easeOutExpo) {
  if (!(duration > 0)) return to
  const t = clamp(elapsed / duration, 0, 1)
  return from + (to - from) * ease(t)
}

/**
 * Format a ticker number. `decimals` fixes the fraction digits so the width does not jump while counting;
 * `style` may be 'decimal', 'percent' (value given in percent, 42 means 42 %), 'currency' or 'compact'.
 */
export function formatTicker(value, { decimals = 0, style = 'decimal', currency = 'USD', locale = formatLocale(), prefix = '', suffix = '' } = {}) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return ''
  const n = Number(value)
  const digits = { minimumFractionDigits: decimals, maximumFractionDigits: decimals }
  let text
  if (style === 'percent') text = new Intl.NumberFormat(locale, { style: 'percent', ...digits }).format(n / 100)
  else if (style === 'currency') text = new Intl.NumberFormat(locale, { style: 'currency', currency, ...digits }).format(n)
  else if (style === 'compact') text = new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: Math.max(decimals, 1) }).format(n)
  else text = new Intl.NumberFormat(locale, digits).format(n)
  return `${prefix}${text}${suffix}`
}

/** Share of the way from min to max, as a whole percent clamped to 0-100. */
export function percentOf(value, min = 0, max = 100) {
  if (!(max > min) || value === null || value === undefined || Number.isNaN(Number(value))) return 0
  return Math.round(clamp(((Number(value) - min) / (max - min)) * 100, 0, 100))
}

/** stroke-dasharray for a circle gauge of radius r that fills `percent`. */
export function gaugeDash(percent, r = 45) {
  const circumference = 2 * Math.PI * r
  const filled = (clamp(percent, 0, 100) / 100) * circumference
  return { circumference, dasharray: `${filled.toFixed(2)} ${circumference.toFixed(2)}` }
}

/**
 * Quadratic curve between two points inside a container, as animated-beam draws it.
 * Rects are DOMRect-like objects; the curve bends by `curvature` px (negative bends up).
 */
export function beamPath(container, from, to, { curvature = 0, startX = 0, startY = 0, endX = 0, endY = 0 } = {}) {
  const sx = from.left - container.left + from.width / 2 + startX
  const sy = from.top - container.top + from.height / 2 + startY
  const ex = to.left - container.left + to.width / 2 + endX
  const ey = to.top - container.top + to.height / 2 + endY
  const cx = (sx + ex) / 2
  const cy = (sy + ey) / 2 - curvature
  return { d: `M ${round(sx)},${round(sy)} Q ${round(cx)},${round(cy)} ${round(ex)},${round(ey)}`, width: container.width, height: container.height }
}

function round(n) { return Math.round(n * 100) / 100 }

/**
 * One step of a typing loop over several phrases. State: { index, length, deleting, hold }.
 * Returns the next state; `text` is what to show. Holds for `holdSteps` ticks at the end of each phrase.
 * `done` is true once nothing more will change: a single phrase is fully typed, or with `loop` false the last
 * phrase is fully typed. The caller stops its timer then.
 */
export function nextTypingState(phrases, state = { index: 0, length: 0, deleting: false, hold: 0 }, holdSteps = 12, loop = true) {
  const list = (phrases || []).filter(Boolean)
  if (!list.length) return { index: 0, length: 0, deleting: false, hold: 0, text: '', done: true }
  const index = state.index % list.length
  const phrase = list[index]
  const lastOne = list.length === 1 || (!loop && index === list.length - 1)
  let { length, deleting, hold } = state
  if (!deleting && lastOne && length >= phrase.length) return { index, length: phrase.length, deleting: false, hold: 0, text: phrase, done: true }
  if (hold > 0) return { index, length, deleting, hold: hold - 1, text: phrase.slice(0, length), done: false }
  if (!deleting) {
    if (length < phrase.length) length += 1
    else { deleting = true; hold = holdSteps }
  } else if (length > 0) length -= 1
  else return { index: (index + 1) % list.length, length: 0, deleting: false, hold: 0, text: '', done: false }
  return { index, length, deleting, hold, text: phrase.slice(0, length), done: !deleting && lastOne && length >= phrase.length }
}

/** Milliseconds until the next typing step; never below 16 ms (one frame), deleting runs twice as fast. */
export function typingDelay(speed, deleting = false) {
  const ms = Number.isFinite(speed) && speed > 0 ? speed : 55
  return Math.max(16, deleting ? ms / 2 : ms)
}

/** A stable string for watching a phrases array, so an inline array literal does not restart the typing. */
export function phrasesKey(phrases) {
  return (phrases || []).map(String).join('\u0000')
}

/**
 * Stable keys for a list that grows at the front (newest first). Objects use `itemKey` (or `id`); objects without
 * one get a sequence number remembered in `ids` (a WeakMap). Primitives are keyed by value plus how many equal
 * values come after them, so duplicates differ and prepending keeps the older keys.
 */
export function listKeys(items, itemKey = 'id', ids = new WeakMap(), counter = { n: 0 }) {
  const seen = new Map()
  const keys = new Array(items.length)
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]
    if (item && typeof item === 'object') {
      const own = item[itemKey] ?? item.id
      if (own !== undefined && own !== null) { keys[i] = `k:${own}`; continue }
      if (!ids.has(item)) ids.set(item, ++counter.n)
      keys[i] = `o:${ids.get(item)}`
    } else {
      const base = `${typeof item}:${String(item)}`
      const n = seen.get(base) || 0
      seen.set(base, n + 1)
      keys[i] = `${base}#${n}`
    }
  }
  return keys
}

/** Largest positive marker value, or 1 when there is none (so shares stay finite). */
export function markerTop(values) {
  const positive = (values || []).map(Number).filter(v => Number.isFinite(v) && v > 0)
  return positive.length ? Math.max(...positive) : 1
}

/**
 * Dot radius on the map grid for a marker value. Missing values (null or undefined) draw at 30 % of the top;
 * 0 and negatives draw at the smallest size; the share is value / top, capped at 1.
 */
export function markerRadius(value, top, { min = 0.9, span = 1.6, fallbackShare = 0.3 } = {}) {
  const t = Number.isFinite(top) && top > 0 ? top : 1
  let share
  if (value === null || value === undefined || value === '') share = fallbackShare
  else {
    const v = Number(value)
    share = Number.isFinite(v) ? clamp(v / t, 0, 1) : fallbackShare
  }
  return min + span * Math.sqrt(share)
}

/** The element a ShimmerButton renders: a real disabled <button> whenever it is disabled, so links cannot fire. */
export function shimmerTag(as, disabled) {
  return disabled ? 'button' : as || 'button'
}

/** Deterministic pseudo-random numbers so decorative layouts (meteors) render the same on every load. */
export function seeded(seed = 1) {
  let s = seed >>> 0 || 1
  return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296 }
}

/** Convert lon/lat to the dotted map grid (equirectangular). */
export function mapPoint(lon, lat, grid) {
  return { x: (lon - grid.lonMin) / grid.step, y: (grid.latMax - lat) / grid.step }
}

/** Expand the run-length rows of the dotted map into [x, y] dot positions. */
export function mapDots(grid) {
  const dots = []
  grid.rows.forEach((row, y) => {
    if (!row) return
    row.split(',').forEach(run => {
      const [start, len] = run.split(':').map(Number)
      for (let x = start; x < start + len; x++) dots.push([x, y])
    })
  })
  return dots
}
