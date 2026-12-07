// Where to put a simulated person on the flat world map: the centre of their saved country (Codex's bundled Natural
// Earth geography), spread a little so people in one country do not sit on one point. Cities are not geocoded.
import { computed, ref, watch } from 'vue'
import { countryCenter } from './audienceGeography'

/** "India, Mixed" or "India / Kenya": the first part that names a known country, as [lon, lat]. */
export function placeOfCountry(text) {
  if (!text) return null
  for (const part of String(text).split(/[,/;&]| and /i)) {
    const centre = countryCenter(part.trim())
    if (centre) return centre
  }
  return null
}

/** A stable spread around a country's centre (degrees), larger when more people share the country. */
export function spread([lon, lat], id, count) {
  const r = Math.min(4.5, 0.6 + Math.sqrt(Math.max(1, count)) * 0.35)
  let h = 2166136261
  for (const c of String(id)) h = Math.imul(h ^ c.charCodeAt(0), 16777619)
  const a = (((h >>> 0) % 3600) / 3600) * 2 * Math.PI
  const d = Math.sqrt((((h >>> 12) >>> 0) % 1000) / 1000) * r
  return [lon + Math.cos(a) * d, lat + Math.sin(a) * d * 0.8]
}

/** The segment colours the 3D audience uses, so both views agree. */
export const SEGMENT_COLORS = ['#25785d', '#507cba', '#a76a40', '#9568aa', '#ab8834', '#278d99', '#b0606b', '#5e7f40']
export const OTHER_SEGMENTS = 'Other segments'
export const OTHER_SEGMENT_COLOR = '#8a8f94'

/**
 * Colours for a list of segments with no repeats. Eight or fewer keep one colour each; past eight, the first seven keep
 * theirs and the rest share one neutral colour under "Other segments", so no two groups look the same and the legend
 * lists every colour on the map.
 */
export function segmentPalette(segments) {
  const list = [...new Set(segments || [])]
  const own = list.length <= SEGMENT_COLORS.length ? list.length : SEGMENT_COLORS.length - 1
  const index = new Map(list.map((seg, i) => [seg, i]))
  const groupOf = (seg) => { const i = index.get(seg); return i !== undefined && i < own ? seg : OTHER_SEGMENTS }
  const colorOf = (seg) => { const i = index.get(seg); return i !== undefined && i < own ? SEGMENT_COLORS[i] : OTHER_SEGMENT_COLOR }
  const legend = list.slice(0, own).map((seg, i) => ({ key: seg, label: seg, color: SEGMENT_COLORS[i] }))
  if (list.length > own) legend.push({ key: OTHER_SEGMENTS, label: `${OTHER_SEGMENTS} (${list.length - own})`, color: OTHER_SEGMENT_COLOR, members: list.slice(own) })
  return { colorOf, groupOf, legend }
}

/**
 * Answer colours from the Okabe-Ito set, which stays apart under red-green colour blindness. Shape carries the answer
 * too: "would buy" is a solid dot, "maybe" a dot with a light centre, "would not" an empty ring.
 */
export const VERDICT_COLORS = { yes: '#0072b2', maybe: '#e69f00', no: '#cc79a7', none: '#8a8f94' }
export const VERDICT_SHAPES = { yes: 'solid', maybe: 'half', no: 'ring', none: 'solid' }
export const VERDICT_LABELS = { yes: 'Would buy', maybe: 'Maybe', no: 'Would not', none: 'Not asked' }
/** A saved would-buy answer ("Yes", "maybe", "NO") as yes | maybe | no, or '' when it is none of those. */
export const verdictKey = (v) => { const k = String(v ?? '').trim().toLowerCase(); return k === 'yes' || k === 'maybe' || k === 'no' ? k : '' }

/** "#ab8834" -> "#17181a" or "#ffffff", whichever reads better on it (WCAG contrast). */
export function readableOn(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || '').trim())
  if (!m) return '#ffffff'
  const lin = (c) => { const v = c / 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
  const n = parseInt(m[1], 16)
  const L = 0.2126 * lin(n >> 16) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255)
  const onWhite = 1.05 / (L + 0.05), onDark = (L + 0.05) / (0.0091 + 0.05) // #17181a
  return onWhite >= onDark ? '#ffffff' : '#17181a'
}

/**
 * How many people the map shows: at their city, near their country's centre, and not on the map at all because no
 * place was saved. The three always add up to everyone.
 */
export function placementCounts(people, located) {
  let atCity = 0, nearCentre = 0, notPlaced = 0
  for (const p of people || []) {
    const l = located?.[String(p.agent_id)]
    if (!l) notPlaced++
    else if (l.exact) atCity++
    else nearCentre++
  }
  return { total: atCity + nearCentre + notPlaced, atCity, nearCentre, notPlaced }
}

/** "12 of 40 people at their city, 25 near their country's centre, 3 not on the map (no place saved)". */
export function placementLine({ total, atCity, nearCentre, notPlaced }) {
  const parts = [`${atCity} of ${total} ${total === 1 ? 'person' : 'people'} at their city`]
  if (nearCentre) parts.push(`${nearCentre} near their country's centre`)
  if (notPlaced) parts.push(`${notPlaced} not on the map (no place saved)`)
  return parts.join(', ')
}

/**
 * The map's person card. It stays closed once the reader closes it (X or Escape), even if the page keeps that person
 * selected or a live refresh selects them again; choosing someone (open) or selecting another person opens it.
 * `selected` is a getter for the selected id.
 */
export function personCard(selected) {
  const closedFor = ref(null)
  watch(selected, (id) => { if (id !== closedFor.value) closedFor.value = null }, { flush: 'sync' })
  return {
    isOpen: computed(() => !!selected() && selected() !== closedFor.value),
    close() { closedFor.value = selected() || null },
    open() { closedFor.value = null }
  }
}

/**
 * People for the person picker: everyone whose name, city, country or segment contains every word of `term`
 * (any order, case and accents ignored), at most `limit` of them, grouped by segment in the run's segment order.
 * Returns { groups: [{ segment, items }], shown, total } where total counts every match.
 */
export function searchPeople(people, term = '', limit = 50) {
  const fold = (s) => String(s ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
  const words = fold(term).split(/\s+/).filter(Boolean)
  const order = [], matches = new Map()
  let total = 0
  for (const p of people || []) {
    const segment = p.segment || 'Unspecified segment'
    if (!matches.has(segment)) { matches.set(segment, []); order.push(segment) }
    const hay = fold([p.name, p.city, p.country, segment].join(' '))
    if (words.length && !words.every((w) => hay.includes(w))) continue
    matches.get(segment).push(p)
    total++
  }
  // take the matches in turn from each segment, so a capped list still shows every segment that matched
  const picked = new Map(order.map((s) => [s, []]))
  let shown = 0
  for (let i = 0; shown < Math.min(limit, total); i++) {
    for (const s of order) {
      const p = matches.get(s)[i]
      if (p && shown < limit) { picked.get(s).push(p); shown++ }
    }
  }
  return { groups: order.filter((s) => picked.get(s).length).map((segment) => ({ segment, items: picked.get(segment) })), shown, total }
}

/** The first `shown` items, with the full count, for lists that load more in steps. */
export function firstOf(list, shown) {
  const all = list || []
  return { items: all.slice(0, Math.max(0, shown)), total: all.length, more: Math.max(0, all.length - shown) }
}
