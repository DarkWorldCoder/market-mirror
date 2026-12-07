import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRunStatusStore } from '../liveRunStatus.js'

function harness(sequence) {
  const calls = [], finished = [], timers = new Map()
  let next = 1
  const store = createRunStatusStore({
    fetchStatus: async (name) => { calls.push(name); return sequence[name].shift() ?? sequence[name].last },
    dispatch: (name, title) => finished.push([name, title]),
    isHidden: () => false,
    setTimer: (fn) => { const id = next++; timers.set(id, fn); return id },
    clearTimer: (id) => timers.delete(id)
  })
  const tick = async () => { for (const fn of [...timers.values()]) fn(); await new Promise((r) => setTimeout(r, 0)) }
  return { store, calls, finished, timers, tick }
}
const running = { run: { runner_status: 'running', current_round: 1, total_rounds: 3 } }
const done = { run: { runner_status: 'completed' }, finished_at: '2026-12-07T10:00:00' }

test('three panels watching one run share one poll and one finished event', async () => {
  const seq = { a: [running, running, done] }; seq.a.last = done
  const h = harness(seq)
  const seen = [[], [], []]
  const stops = seen.map((list) => h.store.watch({ name: 'a', title: 'Run A' }, (e) => list.push(e.kind)))
  await new Promise((r) => setTimeout(r, 0))
  assert.equal(h.timers.size, 1, 'one timer for the run')
  assert.equal(h.calls.length, 1, 'one request on start, not three')
  await h.tick(); await h.tick()
  assert.equal(h.calls.length, 3)
  assert.deepEqual(h.finished, [['a', 'Run A']], 'mm-run-finished fires once')
  for (const list of seen) assert.ok(list.includes('finished') && list.includes('done'))
  // the poll stops only when the last panel goes away
  stops[0](); stops[1]()
  assert.equal(h.timers.size, 1)
  stops[2](); stops[2]()
  assert.equal(h.timers.size, 0)
  assert.deepEqual(h.store.active(), [])
})

test('the Live now panel uses the shared store, not its own interval', () => {
  const src = readFileSync(new URL('../../components/workspace/overview/LiveNow.vue', import.meta.url), 'utf8')
  assert.match(src, /liveRunStatus\(\)/)
  assert.doesNotMatch(src, /setInterval|mm-run-finished/)
})
