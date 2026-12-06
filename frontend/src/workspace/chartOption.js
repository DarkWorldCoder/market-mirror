// Puts an option on an ECharts instance. A null option means "nothing to draw": clear the canvas so the
// previous chart doesn't stay on screen looking like current data. Returns whether a chart was drawn.
export function applyChartOption(chart, option) {
  if (!chart) return false
  if (!option) {
    chart.clear()
    return false
  }
  chart.setOption(option, true)
  return true
}
