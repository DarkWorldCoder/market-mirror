// [run-index] The run index in the browser: ECharts options from the backend's chart specs ({type, title, x, series,
// unit, margins}), plus small formatting helpers for the results summary and the chat cards. Pure, no network.

const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const short = (s, n = 28) => (String(s ?? '').length > n ? String(s).slice(0, n - 1) + '…' : String(s ?? ''))
export const CHART_TYPES = ['bar', 'stacked_bar', 'bar_grouped', 'line', 'funnel']

/** A chart spec the renderer can draw, or null. Unknown types and empty series are dropped. */
export function validSpec(spec) {
  if (!spec || typeof spec !== 'object' || !CHART_TYPES.includes(spec.type)) return null
  const x = Array.isArray(spec.x) ? spec.x.map((v) => String(v ?? '')) : []
  const series = (Array.isArray(spec.series) ? spec.series : [])
    .filter((s) => s && Array.isArray(s.data))
    .map((s) => ({ name: String(s.name ?? ''), key: s.key ? String(s.key) : '', data: s.data.slice(0, x.length).map((v) => num(v) ?? 0) }))
  if (!x.length || !series.length) return null
  const margins = Array.isArray(spec.margins) && spec.margins.length === x.length ? spec.margins : null
  return { type: spec.type, title: String(spec.title || ''), x, series, unit: spec.unit === '%' ? '%' : '', xLabel: String(spec.x_label || ''), margins }
}

/** Colour for a series key: verdicts and sentiment keep their meaning, everything else cycles the palette. */
export function seriesColor(key, i, p) {
  const k = String(key || '').toLowerCase()
  if (k === 'yes' || k === 'pos') return p.yes
  if (k === 'maybe') return p.maybe
  if (k === 'no' || k === 'neg') return p.no
  if (k === 'neu') return p.muted
  return p.series[i % p.series.length]
}

/** "12.5% (9.1–16.3)" or "1,204". */
export function valueText(v, unit = '', margin = null) {
  const n = num(v)
  if (n === null) return '–'
  const body = unit === '%' ? `${Math.round(n * 10) / 10}%` : n.toLocaleString('en-US')
  const lo = num(margin?.[0]), hi = num(margin?.[1])
  return lo !== null && hi !== null ? `${body} (${lo}–${hi})` : body
}

/** Height that keeps every category row readable. */
export function chartHeight(spec) {
  const s = validSpec(spec)
  if (!s) return 0
  if (s.type === 'line') return 240
  return Math.max(180, 56 + 30 * s.x.length + (s.series.length > 1 ? 24 : 0))
}

/** The ECharts option for a spec, with palette `p` (charts.js palette()). */
export function specOption(spec, p) {
  const s = validSpec(spec)
  if (!s) return null
  const pct = s.unit === '%'
  const fmt = (v) => (pct ? `${v}%` : Number(v).toLocaleString('en-US'))
  const legend = s.series.length > 1 ? { top: 0, textStyle: { color: p.muted, fontSize: 11 }, type: 'scroll' } : undefined
  const common = {
    animationDuration: 500,
    textStyle: { color: p.text, fontFamily: 'inherit' },
    grid: { left: 8, right: 40, top: legend ? 30 : 10, bottom: 8, containLabel: true },
    legend
  }
  if (s.type === 'line') {
    return {
      ...common,
      grid: { ...common.grid, right: 16 },
      tooltip: { trigger: 'axis', confine: true, valueFormatter: fmt },
      xAxis: { type: 'category', data: s.x, name: s.xLabel, nameLocation: 'middle', nameGap: 26, axisLabel: { color: p.muted } },
      yAxis: { type: 'value', axisLabel: { color: p.muted, formatter: pct ? '{value}%' : '{value}' }, splitLine: { lineStyle: { color: p.line } } },
      series: s.series.map((ser, i) => ({ name: ser.name, type: 'line', smooth: true, symbolSize: 7, data: ser.data, itemStyle: { color: seriesColor(ser.key, i, p) }, lineStyle: { width: 2 } }))
    }
  }
  const cats = s.x.map((x) => short(x)).reverse()
  const rev = (arr) => [...arr].reverse()
  const tooltip = {
    trigger: 'axis', axisPointer: { type: 'shadow' }, confine: true,
    formatter: (items) => {
      const list = Array.isArray(items) ? items : [items]
      const idx = s.x.length - 1 - (list[0]?.dataIndex ?? 0)
      const head = s.x[idx] ?? ''
      return [head, ...list.map((it) => `${it.marker}${it.seriesName}: ${valueText(it.value, s.unit, s.series.length === 1 ? s.margins?.[idx] : null)}`)].join('<br/>')
    }
  }
  const xAxis = { type: 'value', max: s.type === 'stacked_bar' && pct ? 100 : undefined, axisLabel: { color: p.muted, formatter: pct ? '{value}%' : '{value}', hideOverlap: true }, splitNumber: 4, splitLine: { lineStyle: { color: p.line } } }
  const yAxis = { type: 'category', data: cats, axisLabel: { color: p.text, fontSize: 11, width: 150, overflow: 'truncate' } }
  if (s.type === 'funnel') {
    const first = s.series[0].data[0] || 0
    return {
      ...common,
      tooltip,
      xAxis: { ...xAxis, max: undefined },
      yAxis,
      series: [{ name: s.series[0].name, type: 'bar', barMaxWidth: 22, data: rev(s.series[0].data), itemStyle: { color: p.data, borderRadius: [0, 4, 4, 0] },
        label: { show: true, position: 'right', color: p.muted, formatter: (it) => `${Number(it.value).toLocaleString('en-US')}${first ? ` · ${Math.round((100 * it.value) / first)}%` : ''}` } }]
    }
  }
  const stacked = s.type === 'stacked_bar'
  return {
    ...common,
    tooltip,
    xAxis,
    yAxis,
    series: s.series.map((ser, i) => ({
      name: ser.name || s.title, type: 'bar', stack: stacked ? 'all' : undefined, barMaxWidth: 20, data: rev(ser.data),
      itemStyle: { color: s.series.length === 1 ? p.data : seriesColor(ser.key, i, p), borderRadius: stacked ? 0 : [0, 4, 4, 0] },
      label: s.series.length === 1 ? { show: true, position: 'right', color: p.muted, formatter: (it) => fmt(it.value) } : undefined
    }))
  }
}

/** Rows for the "Show the numbers" table under a chart: [label, ...values]. */
export function specTable(spec) {
  const s = validSpec(spec)
  if (!s) return { head: [], rows: [] }
  const head = [s.xLabel || 'Group', ...s.series.map((ser) => ser.name || 'Value')]
  const rows = s.x.map((x, i) => [x, ...s.series.map((ser) => valueText(ser.data[i], s.unit, s.series.length === 1 ? s.margins?.[i] : null))])
  return { head, rows }
}

/** "Iterate" from "iterate" / "no-go"; '' for nothing. */
export const verdictLabel = (d) => String(d || '').replaceAll('_', ' ').replace(/^no-go$/i, 'No-go').replace(/^./, (c) => c.toUpperCase())

/** The decision a results summary carries: { decision, derived, basis } or null. */
export function summaryDecision(res) {
  const d = res?.decision
  if (!d || !d.decision) return null
  return { decision: String(d.decision), derived: !!res.decision_derived, summary: d.summary || '', basis: res.decision_basis || '', confidence: d.confidence || '' }
}

/** The headline numbers worth a tile (non-zero, plus people and reports). */
export function headlineTiles(res) {
  return (Array.isArray(res?.headline) ? res.headline : []).filter((h) => h && (num(h.value) || ['people', 'reports'].includes(h.key)))
    .map((h) => ({ key: h.key, label: h.label, value: (num(h.value) ?? 0).toLocaleString('en-US') }))
}

/** Plain words for one verdict cell: "0.7% (0.5–1.1)". */
export function shareText(cell) {
  if (!cell) return '–'
  return valueText(cell.pct, '%', [cell.low, cell.high])
}

/** "21.3% (19.9–22.8) of survey answers · 1,328 in the pitch · 4 on the landing page": the survey share and the other
 *  tests' people counted apart, never added into that share. */
export function objectionText(o) {
  if (!o) return ''
  const parts = [num(o.share) !== null ? `${valueText(o.share, '%', [o.low, o.high])} of survey answers` : `${(num(o.people) ?? 0).toLocaleString('en-US')} people`]
  if (num(o.pitch)) parts.push(`${o.pitch.toLocaleString('en-US')} in the pitch`)
  if (num(o.landing)) parts.push(`${o.landing.toLocaleString('en-US')} on the landing page`)
  return parts.join(' · ')
}

/** A short line for a run_index chat card that carries no chart: what the tool returned, in numbers. */
export function cardSummary(card) {
  const d = card?.data || {}
  if (card?.view === 'compare' && d.gap) return d.gap.reading || ''
  if (Array.isArray(d.hits)) return `${(d.matched ?? d.hits.length).toLocaleString('en-US')} matching sayings`
  if (Array.isArray(d.rows)) return `${(d.total ?? 0).toLocaleString('en-US')} rows`
  return card?.note || ''
}
