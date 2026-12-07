// Moving heads for the world map's arcs. The count is capped, and the heads are only
// rebuilt on a slower timer (HEADS_INTERVAL_MS, about 10 times a second), not on every frame:
// a run with thousands of interactions must not rebuild features 60 times a second.
export const MAX_HEADS = 200
export const HEADS_INTERVAL_MS = 100

export function headsDue(lastAt, t, interval = HEADS_INTERVAL_MS) {
  return t - lastAt >= interval
}

export function headFeatures(arcs, t, { max = MAX_HEADS, period = 2400, stride = 0.137 } = {}) {
  const now = arcs.filter((a) => !a.past).slice(0, max)
  return now.map((a, i) => {
    const f = ((t / period) + i * stride) % 1
    const k = Math.min(a.path.length - 1, Math.floor(f * (a.path.length - 1)))
    return { type: 'Feature', geometry: { type: 'Point', coordinates: a.path[k] }, properties: { color: a.color } }
  })
}
