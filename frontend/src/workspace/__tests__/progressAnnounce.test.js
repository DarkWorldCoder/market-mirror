import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { progressMilestone, progressUpdate } from '../progressAnnounce.js'

const homeTemplate = readFileSync(
  fileURLToPath(new URL('../../views/Home.vue', import.meta.url)),
  'utf8'
)

// Simulates one poll per second over a stage, returning the second of each spoken update.
function spokenSeconds(total, doneAt, seconds) {
  let state = null
  const spoken = []
  for (let t = 0; t <= seconds; t++) {
    const update = progressUpdate(state, doneAt(t), total, t * 1000)
    state = update.state
    if (update.due) spoken.push(t)
  }
  return spoken
}

test('progress milestones are 0, 25, 50, 75 and 100 percent', () => {
  assert.equal(progressMilestone(0, 40), 0)
  assert.equal(progressMilestone(9, 40), 0)
  assert.equal(progressMilestone(10, 40), 25)
  assert.equal(progressMilestone(20, 40), 50)
  assert.equal(progressMilestone(30, 40), 75)
  assert.equal(progressMilestone(40, 40), 100)
  assert.equal(progressMilestone(0, 0), 0)
})

test('a fast stage announces each quarter once plus the final one, not every poll', () => {
  // 100 buyers, one per second, finishes at 100 seconds.
  const spoken = spokenSeconds(100, (t) => Math.min(t, 100), 100)
  assert.deepEqual(spoken, [25, 50, 75, 100])
})

test('a slow stage is still announced every 30 seconds', () => {
  // Nothing finishes for 95 seconds.
  const spoken = spokenSeconds(100, () => 0, 95)
  assert.deepEqual(spoken, [30, 60, 90])
})

test('the first poll of a stage only starts the clock', () => {
  assert.equal(progressUpdate(null, 50, 100, 0).due, false)
})

test('the visible progress text is not inside a live region', () => {
  // The counter is shown on every poll; it must not be a role="status" element.
  assert.doesNotMatch(homeTemplate, /role="status"[^>]*>\s*\{\{\s*progress\s*\}\}/)
  const runningBlock = homeTemplate.match(/<div v-if="running"[^>]*>[\s\S]*?<\/div>/)
  assert.ok(runningBlock, 'running block not found')
  assert.doesNotMatch(runningBlock[0].split('\n')[0], /role=/)
  assert.doesNotMatch(homeTemplate, /stage-status" role="status"/)
})

test('spoken progress and completion use live regions', () => {
  // Only the sparse spoken line is a status region in the stage block.
  assert.match(homeTemplate, /role="status"[\s\S]*?\{\{ progressSpoken \}\}/)
  // Completion and other messages still speak through the message region.
  assert.match(homeTemplate, /class="notice" role="status">\{\{ message \}\}/)
})
