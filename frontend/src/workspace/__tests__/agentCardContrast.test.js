import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
// the colour tokens live in design-system.css (light on .ws and overlays, dark on [data-theme='dark'])
const tokens = read('../../assets/design-system.css')
const cards = read('../../components/workspace/agent/agent-cards.css')
const features = read('../../assets/workspace-features.css')
const LIGHT = '.ws, .ws-overlay, .mm-auth, .ws-light {'
const DARK = ".ws[data-theme='dark']"

// Value of a custom property inside the first block whose selector matches `selector`.
function token(source, selector, name) {
  const start = source.indexOf(selector)
  assert.notEqual(start, -1, `no block for ${selector}`)
  const body = source.slice(source.indexOf('{', start), source.indexOf('}', start))
  const m = body.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`))
  assert.ok(m, `--${name} not set in ${selector}`)
  return m[1]
}

function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

// The primary button's text colour, resolved against the theme tokens.
const primaryText = (theme) => {
  const rule = cards.match(/\.agent-options button\.primary[^{]*\{([^}]*)\}/)
  assert.ok(rule, 'primary button rule not found')
  const color = rule[1].match(/(?:^|;|\s)color:\s*([^;]+)/)[1].trim()
  const v = color.match(/^var\(--([\w-]+)\)$/)
  if (v) return token(tokens, theme, v[1])
  return color === 'white' ? '#ffffff' : color
}

test('primary agent card buttons keep 4.5:1 text contrast in dark mode', () => {
  const dark = primaryText(DARK)
  const accent = token(tokens, DARK, 'accent')
  const ratio = contrast(dark, accent)
  assert.ok(ratio >= 4.5, `dark primary button text contrast ${ratio.toFixed(2)}:1 is below 4.5:1`)
  assert.equal(primaryText(LIGHT), '#ffffff', 'light mode primary button text should stay white')
})

test('project dialog submit keeps 4.5:1 text contrast in dark mode', () => {
  const rule = features.match(/\.ws-overlay(?:\[data-theme='dark'\])? \.direct-project-actions button\[type='submit'\][^{]*\{([^}]*)\}/)
  assert.ok(rule, 'project dialog submit rule not found')
  const v = rule[1].match(/color:\s*var\(--([\w-]+)\)/)
  assert.ok(v, 'project dialog submit text should use a theme token')
  const ratio = contrast(token(tokens, DARK, v[1]), token(tokens, DARK, 'accent'))
  assert.ok(ratio >= 4.5, `dark project submit text contrast ${ratio.toFixed(2)}:1 is below 4.5:1`)
})
