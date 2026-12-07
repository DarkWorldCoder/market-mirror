import assert from 'node:assert/strict'
import test from 'node:test'
import {
  DEFAULT_WIDTH, MAX_HISTORY, MIN_WIDTH, VIEWPORTS, WIDTH_KEY, afterInstall, back, browserClient, canBack, canForward, clampWidth,
  current, displayUrl, downloadText, emptyHistory, entryFromObservation, forward, historyFrom, isBrowserMissing,
  keyWidth, loadWidth, newCaptures, normalizeUrl, push, replace, safeImagePath, saveWidth, viewportOf, widthBounds,
} from '../browserPanel.js'

const id = n => `br_${String(n).padStart(24, '0')}`
const obs = (n, extra = {}) => ({
  session_id: id(n), url: `https://example.com/${n}`, title: `Page ${n}`,
  screenshots: [{ label: 'Page top', url: `/api/workspace/browser/${id(n)}/image?frame=0` }], ...extra,
})
const entry = (n, viewport) => entryFromObservation(obs(n), viewport)

function storage(initial = {}) {
  const map = new Map(Object.entries(initial))
  return { getItem: k => (map.has(k) ? map.get(k) : null), setItem: (k, v) => map.set(k, String(v)), map }
}

test('history walks back and forward and a new page drops the forward entries', () => {
  let h = emptyHistory()
  assert.equal(current(h), null)
  assert.equal(canBack(h), false)
  h = push(h, entry(1)); h = push(h, entry(2)); h = push(h, entry(3))
  assert.equal(current(h).title, 'Page 3')
  h = back(back(h))
  assert.equal(current(h).title, 'Page 1')
  assert.equal(canBack(h), false)
  assert.equal(canForward(h), true)
  assert.equal(back(h), h)
  h = forward(h)
  assert.equal(current(h).title, 'Page 2')
  h = push(h, entry(4))
  assert.deepEqual(h.entries.map(e => e.title), ['Page 1', 'Page 2', 'Page 4'])
  assert.equal(canForward(h), false)
  assert.equal(forward(h), h)
})

test('reload and viewport changes replace the shown entry; pushing the same capture twice is a no-op', () => {
  let h = historyFrom([entry(1), entry(2)])
  h = back(h)
  h = replace(h, entry(9, 'phone'))
  assert.deepEqual(h.entries.map(e => e.title), ['Page 9', 'Page 2'])
  assert.equal(current(h).viewport, 'phone')
  assert.equal(push(historyFrom([entry(5)]), entry(5)).entries.length, 1)
  assert.equal(replace(emptyHistory(), entry(1)).index, 0)
})

test('history keeps at most the last entries and finds new captures from the chat', () => {
  const many = Array.from({ length: MAX_HISTORY + 5 }, (_, i) => entry(i))
  const h = historyFrom(many)
  assert.equal(h.entries.length, MAX_HISTORY)
  assert.equal(current(h).title, `Page ${MAX_HISTORY + 4}`)
  const seeded = historyFrom([entry(1)])
  assert.deepEqual(newCaptures(seeded, [obs(1), obs(2), null, { title: 'no id' }]).map(o => o.session_id), [id(2)])
})

test('observations keep only safe images and links', () => {
  const e = entryFromObservation(obs(1, {
    screenshots: [{ label: 'Top', url: '/api/workspace/browser/br_x/image' }, { label: 'Ok', url: `/api/workspace/browser/${id(1)}/image?frame=1` }],
    links: [{ text: ' Pricing ', url: 'https://example.com/pricing' }, { text: 'bad', url: 'javascript:alert(1)' }, { url: 'https://u:p@example.com' }],
    viewport: 'tablet',
  }))
  assert.deepEqual(e.frames.map(f => f.label), ['Ok'])
  assert.deepEqual(e.links, [{ text: 'Pricing', url: 'https://example.com/pricing' }])
  assert.equal(e.viewport, 'tablet')
  assert.equal(entryFromObservation(obs(2, { viewport: 'watch' })).viewport, 'desktop')
  assert.equal(entryFromObservation(null), null)
  assert.equal(safeImagePath('https://evil.example/x.png'), '')
})

test('viewports are desktop, tablet and phone; unknown ids fall back to desktop', () => {
  assert.deepEqual(VIEWPORTS.map(v => v.id), ['desktop', 'tablet', 'phone'])
  assert.equal(viewportOf('phone').width, 390)
  assert.equal(viewportOf('fridge').id, 'desktop')
})

test('typed addresses get https and refuse other schemes or credentials', () => {
  assert.equal(normalizeUrl(' example.com/pricing '), 'https://example.com/pricing')
  assert.equal(normalizeUrl('http://example.com'), 'http://example.com/')
  assert.throws(() => normalizeUrl(''), /Type a web address/)
  assert.throws(() => normalizeUrl('javascript:alert(1)'), /Only http and https/)
  assert.throws(() => normalizeUrl('file:///etc/passwd'), /Only http and https/)
  assert.throws(() => normalizeUrl('https://user:pw@example.com'), /username or password/)
  assert.throws(() => normalizeUrl('intranet'), /full web address/)
  assert.throws(() => normalizeUrl(`https://example.com/${'a'.repeat(2048)}`), /2,048/)
  assert.equal(displayUrl('https://www.example.com/a?b=1'), 'example.com/a?b=1')
})

test('panel width is clamped, remembered and survives broken storage', () => {
  const s = storage()
  assert.equal(loadWidth(s, 1440), DEFAULT_WIDTH)
  assert.equal(saveWidth(s, 600, 1440), 600)
  assert.equal(s.map.get(WIDTH_KEY), '600')
  assert.equal(loadWidth(s, 1440), 600)
  assert.equal(loadWidth(storage({ [WIDTH_KEY]: '5000' }), 1440), widthBounds(1440).max)
  assert.equal(loadWidth(storage({ [WIDTH_KEY]: 'abc' }), 1440), DEFAULT_WIDTH)
  assert.equal(clampWidth(10, 1440), MIN_WIDTH)
  const broken = { getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') } }
  assert.equal(loadWidth(broken, 1440), DEFAULT_WIDTH)
  assert.equal(saveWidth(broken, 700, 1440), 700)
  assert.equal(loadWidth(null, 1440), DEFAULT_WIDTH)
})

test('divider keys move the width and Home/End jump to the bounds', () => {
  const { min, max } = widthBounds(1440)
  assert.equal(keyWidth(480, 'ArrowLeft', false, 1440), 496)
  assert.equal(keyWidth(480, 'ArrowRight', true, 1440), 416)
  assert.equal(keyWidth(480, 'Home', false, 1440), min)
  assert.equal(keyWidth(480, 'End', false, 1440), max)
  assert.equal(keyWidth(480, 'Enter', false, 1440), null)
})

test('the missing-browser error is recognised from both server messages', () => {
  assert.equal(isBrowserMissing('Browser support is not installed or unavailable. Install the backend browser extra'), true)
  assert.equal(isBrowserMissing('Browser support is not installed: cd backend && uv sync'), true)
  assert.equal(isBrowserMissing('Another browser observation is in progress.'), false)
  assert.equal(isBrowserMissing(undefined), false)
})

test('after an install the chat card offers a retry instead of resending; the panel retakes its snapshot', () => {
  assert.equal(afterInstall(false), 'offer')
  assert.equal(afterInstall(true), 'retry')
})

test('client calls only the browser routes with fixed bodies', async () => {
  const calls = []
  const client = browserClient(async (path, options = {}) => { calls.push([path, options.method || 'GET', options.body]); return {} })
  await client.status(); await client.status(true); await client.install(); await client.progress('a/b'); await client.cancel('a/b'); await client.observe('https://example.com/', 'phone')
  await client.observe('https://example.com/', 'fridge')
  assert.deepEqual(calls, [
    ['/api/workspace/browser/support', 'GET', undefined],
    ['/api/workspace/browser/support?refresh=1', 'GET', undefined],
    ['/api/workspace/browser/support/install', 'POST', { confirm: true }],
    ['/api/workspace/browser/support/install/a%2Fb', 'GET', undefined],
    ['/api/workspace/browser/support/install/a%2Fb/cancel', 'POST', {}],
    ['/api/workspace/browser/observe', 'POST', { url: 'https://example.com/', viewport: 'phone' }],
    ['/api/workspace/browser/observe', 'POST', { url: 'https://example.com/', viewport: 'desktop' }],
  ])
  assert.equal(downloadText(305), 'about 300 MB')
  assert.equal(downloadText(45), 'about 45 MB')
  assert.equal(downloadText(0), 'a small download')
})
