import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

// geoPlace.js reads the bundled country shapes (a JSON import), so it loads through Vite like the app does.
let server, geo
test.before(async () => {
  server = await createServer({ configFile: false, plugins: [vue()], optimizeDeps: { noDiscovery: true }, server: { middlewareMode: true, hmr: false, watch: null } })
  geo = await server.ssrLoadModule('/src/workspace/geoPlace.js')
})
test.after(() => server?.close())

test('eight or fewer segments keep one colour each and the legend lists them all', () => {
  const segs = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
  const p = geo.segmentPalette(segs)
  assert.deepEqual(segs.map(p.colorOf), geo.SEGMENT_COLORS)
  assert.equal(p.legend.length, 8)
  assert.ok(p.legend.every((l) => !l.members))
  assert.equal(p.groupOf('H'), 'H')
})

test('past eight segments no two groups share a colour and the legend names every colour shown', () => {
  const segs = Array.from({ length: 11 }, (_, i) => `Segment ${i + 1}`)
  const p = geo.segmentPalette(segs)
  const own = segs.slice(0, 7).map(p.colorOf)
  assert.equal(new Set(own).size, 7)
  assert.ok(!own.includes(geo.OTHER_SEGMENT_COLOR))
  for (const s of segs.slice(7)) {
    assert.equal(p.colorOf(s), geo.OTHER_SEGMENT_COLOR)
    assert.equal(p.groupOf(s), geo.OTHER_SEGMENTS)
  }
  assert.equal(p.legend.length, 8)
  const other = p.legend.at(-1)
  assert.equal(other.label, 'Other segments (4)')
  assert.deepEqual(other.members, segs.slice(7))
  // every colour used on the map has a legend row
  const shown = new Set(segs.map(p.colorOf))
  assert.deepEqual(new Set(p.legend.map((l) => l.color)), shown)
})

test('an unknown segment falls into the neutral group, not someone else\'s colour', () => {
  const p = geo.segmentPalette(['A', 'B'])
  assert.equal(p.colorOf('Z'), geo.OTHER_SEGMENT_COLOR)
})

test('answer colours differ for red-green colour blindness and carry a shape', () => {
  // simulate deuteranopia (Machado et al. 2009, severity 1) and check the three answers stay apart
  const lin = (c) => { const v = c / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
  const rgb = (hex) => [0, 2, 4].map((i) => lin(parseInt(hex.slice(1 + i, 3 + i), 16)))
  const M = [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]]
  const deut = (hex) => { const c = rgb(hex); return M.map((r) => r[0] * c[0] + r[1] * c[1] + r[2] * c[2]) }
  const dist = (a, b) => Math.hypot(...a.map((v, i) => v - b[i]))
  const { yes, maybe, no } = geo.VERDICT_COLORS
  for (const [a, b] of [[yes, maybe], [yes, no], [maybe, no]]) assert.ok(dist(deut(a), deut(b)) > 0.15, `${a} and ${b} look alike under deuteranopia`)
  assert.equal(new Set(['yes', 'maybe', 'no'].map((k) => geo.VERDICT_SHAPES[k])).size, 3)
})

test('readableOn picks the text colour with more contrast', () => {
  assert.equal(geo.readableOn('#ffffff'), '#17181a')
  assert.equal(geo.readableOn('#000000'), '#ffffff')
  assert.equal(geo.readableOn('#25785d'), '#ffffff')
  assert.equal(geo.readableOn('#ab8834'), '#17181a')
  assert.equal(geo.readableOn('not a colour'), '#ffffff')
})

test('placement counts add up to everyone, including a person with no city and no country', () => {
  const people = [{ agent_id: 1 }, { agent_id: 2 }, { agent_id: 3 }, { agent_id: 4 }]
  const located = { 1: { exact: true }, 2: { exact: false }, 3: { exact: true } } // person 4 has no place saved
  const c = geo.placementCounts(people, located)
  assert.deepEqual(c, { total: 4, atCity: 2, nearCentre: 1, notPlaced: 1 })
  assert.equal(c.atCity + c.nearCentre + c.notPlaced, people.length)
  assert.equal(geo.placementLine(c), "2 of 4 people at their city, 1 near their country's centre, 1 not on the map (no place saved)")
  assert.equal(geo.placementLine(geo.placementCounts([{ agent_id: 9 }], { 9: { exact: true } })), '1 of 1 person at their city')
  assert.deepEqual(geo.placementCounts([], {}), { total: 0, atCity: 0, nearCentre: 0, notPlaced: 0 })
})

test('a person with neither city nor country gets no country place', () => {
  assert.equal(geo.placeOfCountry(''), null)
  assert.equal(geo.placeOfCountry(undefined), null)
  assert.ok(Array.isArray(geo.placeOfCountry('India, Mixed')))
})

test('the person card closes and stays closed while the page keeps the same person selected', async () => {
  const { ref, nextTick } = await import('vue')
  const selected = ref('12')
  const card = geo.personCard(() => selected.value)
  assert.equal(card.isOpen.value, true)
  card.close()
  assert.equal(card.isOpen.value, false)
  // a parent that ignores the empty select, or a live refresh that selects the same person again
  selected.value = '12'
  await nextTick()
  assert.equal(card.isOpen.value, false)
  // choosing the same person again from the map or the list opens it
  card.open()
  assert.equal(card.isOpen.value, true)
  card.close()
  // selecting someone else opens the card for them
  selected.value = '7'
  await nextTick()
  assert.equal(card.isOpen.value, true)
  // the parent clearing the selection closes it too
  selected.value = ''
  await nextTick()
  assert.equal(card.isOpen.value, false)
})

test('searchPeople matches every word, caps the list and groups by segment', () => {
  const people = [
    { agent_id: 1, name: 'Subhajit Mukherjee', city: 'Siliguri', country: 'India', segment: 'India young professionals' },
    { agent_id: 2, name: 'José Reyes', city: 'Cebu City', country: 'Philippines', segment: 'Philippines parents' },
    { agent_id: 3, name: 'Asha Patel', city: 'Pune', country: 'India', segment: 'India parents' },
    { agent_id: 4, name: 'Ravi Kumar', city: 'Pune', country: 'India', segment: 'India young professionals' },
    { agent_id: 5, name: 'No Segment' }
  ]
  const all = geo.searchPeople(people, '')
  assert.equal(all.total, 5)
  assert.deepEqual(all.groups.map((g) => g.segment), ['India young professionals', 'Philippines parents', 'India parents', 'Unspecified segment'])
  assert.deepEqual(all.groups[0].items.map((p) => p.agent_id), [1, 4])
  // accents and word order do not matter; every word must match somewhere
  assert.deepEqual(geo.searchPeople(people, 'jose cebu').groups.flatMap((g) => g.items.map((p) => p.agent_id)), [2])
  assert.deepEqual(geo.searchPeople(people, 'pune india').groups.flatMap((g) => g.items.map((p) => p.agent_id)), [4, 3]) // grouped by segment
  assert.equal(geo.searchPeople(people, 'nobody here').total, 0)
  // the cap keeps the count of every match
  const many = Array.from({ length: 120 }, (_, i) => ({ agent_id: i, name: `Person ${i}`, segment: i % 2 ? 'A' : 'B' }))
  const capped = geo.searchPeople(many, 'person', 50)
  assert.equal(capped.shown, 50)
  assert.equal(capped.total, 120)
  assert.equal(capped.groups.reduce((n, g) => n + g.items.length, 0), 50)
  // a capped list takes from every segment in turn
  assert.deepEqual(capped.groups.map((g) => [g.segment, g.items.length]), [['B', 25], ['A', 25]])
  const lopsided = [...Array.from({ length: 80 }, (_, i) => ({ agent_id: i, name: `A${i}`, segment: 'Big' })), { agent_id: 99, name: 'Solo', segment: 'Small' }]
  assert.deepEqual(geo.searchPeople(lopsided, '', 10).groups.map((g) => [g.segment, g.items.length]), [['Big', 9], ['Small', 1]])
})

test('firstOf shows a page of a list with the full count', () => {
  const list = Array.from({ length: 95 }, (_, i) => i)
  assert.deepEqual(geo.firstOf(list, 40), { items: list.slice(0, 40), total: 95, more: 55 })
  assert.equal(geo.firstOf(list, 120).more, 0)
  assert.deepEqual(geo.firstOf(null, 40), { items: [], total: 0, more: 0 })
})
