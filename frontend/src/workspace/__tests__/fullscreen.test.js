import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import test from 'node:test'
import { canGoFullscreen } from '../fullscreen.js'

// The map component is checked as source text, like the other component tests in this folder: the button must be
// rendered only when canFull is true, and toggleFull must never call requestFullscreen when canFull is false.
const source = readFileSync(fileURLToPath(new URL('../../components/workspace/RealWorldMap.vue', import.meta.url)), 'utf8')
const fullButton = source.match(/<button[^>]*@click="toggleFull"[^>]*>/)?.[0] || ''
const toggleBody = source.match(/function toggleFull\(\) \{[\s\S]*?\n\}/)?.[0] || ''

test('the full screen button is hidden where the browser reports full screen off', () => {
  assert.equal(canGoFullscreen({ fullscreenEnabled: false }), false)
})

test('the full screen button stays where full screen is available', () => {
  assert.equal(canGoFullscreen({ fullscreenEnabled: true }), true)
  assert.equal(canGoFullscreen({}), true)
})

test('the map renders the full screen button only when the browser can go full screen', () => {
  assert.ok(fullButton, 'the full screen button must call toggleFull')
  assert.ok(/<button v-if="canFull"/.test(fullButton), 'the full screen button must be wrapped in v-if="canFull"')
  assert.ok(/canFull(?:\.value)? = canGoFullscreen\((?:globalThis\.)?document\)/.test(source), 'canFull must come from canGoFullscreen(document)')
})

test('toggleFull never asks for full screen when the browser cannot provide it', () => {
  assert.ok(toggleBody, 'toggleFull must exist in RealWorldMap.vue')
  assert.ok(/else if \(canFull(?:\.value)?\) root\.value\?\.requestFullscreen\?\.\(\)/.test(toggleBody), 'requestFullscreen must run only when canFull is true')
  assert.ok(/document\.exitFullscreen/.test(toggleBody), 'Exit full screen must still work when already full screen')
})
