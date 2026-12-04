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
 */
export function nextTypingState(phrases, state = { index: 0, length: 0, deleting: false, hold: 0 }, holdSteps = 12) {
  const list = (phrases || []).filter(Boolean)
  if (!list.length) return { index: 0, length: 0, deleting: false, hold: 0, text: '' }
  const index = state.index % list.length
  const phrase = list[index]
  let { length, deleting, hold } = state
  if (hold > 0) return { index, length, deleting, hold: hold - 1, text: phrase.slice(0, length) }
  if (!deleting) {
    if (length < phrase.length) length += 1
    else { deleting = list.length > 1; hold = holdSteps }
  } else if (length > 0) length -= 1
  else return { index: (index + 1) % list.length, length: 0, deleting: false, hold: 0, text: '' }
  return { index, length, deleting, hold, text: phrase.slice(0, length) }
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
