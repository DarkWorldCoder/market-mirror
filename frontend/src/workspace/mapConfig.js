// Where the map may load tiles from, set by the server (MM_MAP_TILES): the free OpenFreeMap and NASA hosts,
// your own tile server, or "off" (no outside requests: only the offline country map). Loaded once.
export const DEFAULT_MAP_CONFIG = {
  mode: 'openfreemap',
  streets: 'https://tiles.openfreemap.org/styles/liberty',
  dark: 'https://tiles.openfreemap.org/styles/dark',
  satellite: 'https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/GoogleMapsCompatible_Level8/{z}/{y}/{x}.jpeg',
  satellite_attribution: 'NASA Blue Marble via GIBS',
  glyphs: 'https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf'
}

/** Which map types this server allows, in the order the switcher shows them. */
export function availableBasemaps(config) {
  const c = config || DEFAULT_MAP_CONFIG
  const out = []
  if (c.streets) out.push('auto')
  if (c.satellite) out.push('satellite')
  if (c.dark) out.push('dark')
  out.push('simple')
  return out
}

/** A saved choice that this server no longer allows falls back to the first one it does. */
export function allowedBasemap(choice, config) {
  const list = availableBasemaps(config)
  return list.includes(choice) ? choice : list[0]
}

/**
 * The switcher's satellite thumbnail: one fixed tile of the configured satellite host (so a team's own
 * server is the only host the page contacts). Null when the config has not loaded yet, when satellite is
 * off, or when the template cannot be turned into a plain URL (unknown placeholders, or characters that
 * would break the CSS url()), so nothing is requested in those cases.
 */
export function satellitePreviewUrl(config) {
  if (!config || !config.satellite) return null
  const z = 2, x = 2, y = 1
  const url = config.satellite
    .replace(/\{z\}/g, String(z))
    .replace(/\{x\}/g, String(x))
    .replace(/\{-y\}/g, String(2 ** z - 1 - y))
    .replace(/\{y\}/g, String(y))
    .replace(/\{s\}/g, 'a')
  if (/[{}]/.test(url) || /["\\\r\n]/.test(url)) return null
  return url
}

/** Prefer the failed request URL; some MapLibre errors identify only the source. */
export function tileErrorSource(event, style) {
  if (event?.error?.url) return String(event.error.url)
  const tiles = style?.sources?.[event?.sourceId]?.tiles
  if (Array.isArray(tiles) && tiles[0]) return String(tiles[0])
  return String(event?.sourceId || event?.error?.message || '')
}

/** Whether a JSON parse error belongs to the active remote style response. */
export function isStyleResponseParseFailure(event, pendingStyleUrl) {
  return Boolean(
    pendingStyleUrl
    && !event?.sourceId
    && !event?.error?.url
    && event?.error?.name === 'SyntaxError'
  )
}

/**
 * Whether a map error came from a street or satellite tile or style host, so the map should fall back to the
 * offline map. Only tile and style URLs count: a message that merely contains the word "style" does not.
 */
export function isTileFailure(src, config, base) {
  if (!src) return false
  let pathname = src
  try { pathname = new URL(src, base).pathname.replace(/%7B/gi, '{').replace(/%7D/gi, '}') } catch { pathname = src.split(/[?#]/, 1)[0] }
  // Sprite and other standalone image assets can share the configured style host. Raster tiles
  // remain eligible when their URL ends in a zoom/x/y coordinate path.
  const rasterImage = /\.(?:png|jpe?g|webp|gif|avif|svg)$/i.test(pathname)
  const rasterTile = /(?:^|\/)\d+\/\d+\/\d+(?:\.[^.]+)?$/i.test(pathname)
    || /(?:^|\/)\{z\}\/\{[xy]\}\/\{[xy]\}(?:\.[^.]+)?$/i.test(pathname)
  if (rasterImage && !rasterTile) return false
  if (/openfreemap|gibs|openmaptiles|\/styles?\/|style\.json|\/tiles?\/\d+\/\d+\/\d+|\.(pbf|mvt)(\?|$)/i.test(src)) return true
  const c = config || DEFAULT_MAP_CONFIG
  return [c.streets, c.dark, c.satellite].some((u) => {
    try { return u && src.includes(new URL(u.replace(/[{}]/g, ''), base).host) } catch { return false }
  })
}

let pending = null
export function loadMapConfig(url = `${import.meta.env?.BASE_URL || '/'}geo/map-config.json`) {
  if (!pending) {
    pending = fetch(url).then((r) => (r.ok ? r.json() : null)).then((d) => (d && d.mode ? d : DEFAULT_MAP_CONFIG)).catch(() => DEFAULT_MAP_CONFIG)
  }
  return pending
}
