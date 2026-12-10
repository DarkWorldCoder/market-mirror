import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import test from 'node:test'

const read = (path) => readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')
const realWorldMap = read('../../components/workspace/RealWorldMap.vue')
const worldFlowMap = read('../../components/workspace/WorldFlowMap.vue')
const runView = read('../../components/workspace/RunView.vue')

test('the map lets one-finger drags scroll the page on touch screens', () => {
  assert.match(realWorldMap, /matchMedia\('\(pointer: coarse\)'\)/)
  assert.match(realWorldMap, /cooperativeGestures: touch,/)
  assert.doesNotMatch(realWorldMap, /cooperativeGestures: false/)
})

test('the run page map is shorter at phone width', () => {
  assert.match(runView, /:height="isPhone \? 260 : 520"/)
  assert.match(runView, /matchMedia\('\(max-width: 600px\)'\)/)
})

test('the map height reaches RealWorldMap through WorldFlowMap', () => {
  assert.match(worldFlowMap, /<RealWorldMap[\s\S]*?:theme="theme" :height="height"/)
})
