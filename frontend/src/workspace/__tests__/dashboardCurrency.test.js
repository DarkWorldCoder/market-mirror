import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

const ui = readFileSync(new URL('../../../../backend/claude_cli/ui.py', import.meta.url), 'utf8')
const helpers = ui.slice(ui.indexOf('function cellText('), ui.indexOf('function sortTable('))
const cellNum = runInNewContext(helpers + '\ncellNum')
const cell = (textContent, value) => ({
  textContent,
  hasAttribute: key => key === 'data-value' && value !== undefined,
  getAttribute: key => key === 'data-value' ? value : null,
})

test('dashboard sorts by the amount behind a formatted price', () => {
  const prices = [cell('USD 950.00', '950.0'), cell('USD 1,200', '1200.0')]
  prices.sort((a, b) => cellNum(b) - cellNum(a))
  assert.equal(prices[0].textContent, 'USD 1,200')
  assert.equal(cellNum(cell('$0.00', '0.0')), 0)
  assert.ok(Number.isNaN(cellNum(cell('SKU 100'))))
  assert.equal(cellNum(cell('12.5%')), 12.5)
})

test('explicit text sorting wins over a leading number', () => {
  const code = ui.slice(ui.indexOf('function cellText('), ui.indexOf('document.querySelectorAll(\'table.sortable'))
  const sortTable = runInNewContext(code + '\nsortTable')
  const rows = ['2 items', '10 items', '3 items'].map(text => ({ cells: [cell(text)] }))
  const tbody = {
    rows,
    appendChild(row) {
      rows.splice(rows.indexOf(row), 1)
      rows.push(row)
    },
  }
  const attrs = { 'data-sort': 'text' }
  const th = {
    cellIndex: 0,
    closest: () => ({ tBodies: [tbody], querySelectorAll: () => [th] }),
    classList: { contains: () => false },
    getAttribute: key => attrs[key],
    setAttribute: (key, value) => { attrs[key] = value },
  }
  sortTable(th)
  assert.deepEqual(rows.map(row => row.cells[0].textContent), ['10 items', '2 items', '3 items'])
  delete attrs['data-sort']
  delete attrs['aria-sort']
  sortTable(th)
  assert.deepEqual(rows.map(row => row.cells[0].textContent), ['10 items', '3 items', '2 items'])
})
