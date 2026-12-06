import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const { modeIndexFromShortcut } = await import('../runModeShortcut.js')

// the tab ids the shortcut is checked against must be the ids RunView really uses
const runView = readFileSync(new URL('../../components/workspace/RunView.vue', import.meta.url), 'utf8')
const tabIds = [...runView.match(/const tabs = \[(.*)\]/)[1].matchAll(/\{ id: '([^']+)'/g)].map(m => m[1])

test('the tab ids in the test match the tabs RunView renders', () => {
  assert.deepEqual(tabIds, ['results', 'market', 'people', 'thinking', 'activity', 'feed'])
  assert.equal(modeIndexFromShortcut({ altKey: true, key: '¡', code: 'Digit1' }, tabIds[0]), 0)
})

test('Option+1 on macOS (key is ¡) still selects mode 1 on the Results tab', () => {
  assert.equal(modeIndexFromShortcut({ altKey: true, key: '¡', code: 'Digit1' }, 'results'), 0)
})

test('Option+2..4 select modes by physical key on the Results tab', () => {
  assert.equal(modeIndexFromShortcut({ altKey: true, key: '™', code: 'Digit2' }, 'results'), 1)
  assert.equal(modeIndexFromShortcut({ altKey: true, key: '£', code: 'Digit3' }, 'results'), 2)
  assert.equal(modeIndexFromShortcut({ altKey: true, key: '¢', code: 'Digit4' }, 'results'), 3)
})

test('the shortcut does nothing on the Audience, Activity and feed tabs', () => {
  for (const tab of ['market', 'people', 'thinking', 'activity', 'feed']) {
    assert.equal(modeIndexFromShortcut({ altKey: true, key: '¡', code: 'Digit1' }, tab), -1)
  }
})

test('plain digits and other Alt keys do nothing', () => {
  assert.equal(modeIndexFromShortcut({ altKey: false, key: '1', code: 'Digit1' }, 'results'), -1)
  assert.equal(modeIndexFromShortcut({ altKey: true, key: '5', code: 'Digit5' }, 'results'), -1)
  assert.equal(modeIndexFromShortcut({ altKey: true, ctrlKey: true, key: '1', code: 'Digit1' }, 'results'), -1)
})
