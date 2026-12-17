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
