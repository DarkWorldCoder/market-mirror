import test from 'node:test'
import assert from 'node:assert/strict'
import { capUse } from '../overviewInsights.js'

test('spend against the caps counts only runs that recorded a cap', () => {
  assert.equal(capUse([]), null)
  assert.equal(capUse([{ spent_usd: 2 }, { spent_usd: 1, limit_usd: 0 }]), null)
  assert.deepEqual(capUse([{ spent_usd: 2, limit_usd: 5 }, { spent_usd: 4, limit_usd: 5 }, { spent_usd: 9 }]), { spent: 6, cap: 10, runs: 2, percent: 60 })
  // a capped run can overshoot slightly; the percent says so
  assert.equal(capUse([{ spent_usd: 5.2, limit_usd: 5 }]).percent, 104)
  assert.equal(capUse(null), null)
})
