import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync } from 'node:fs'

// The workspace shows no "Simulated" chips or labels (notes go behind an (i) hint). The chat's own cards follow it.
const dirs = ['../../components/workspace/agent/', '../../components/workspace/chat/']

test('agent and chat cards carry no Simulated chip', () => {
  assert.equal(existsSync(new URL('../../components/workspace/agent/SimulatedBadge.vue', import.meta.url)), false)
  for (const dir of dirs) {
    const url = new URL(dir, import.meta.url)
    for (const file of readdirSync(url).filter((f) => f.endsWith('.vue'))) {
      const tpl = readFileSync(new URL(file, url), 'utf8').split('<script')[0].replace(/<!--[\s\S]*?-->/g, '')
      assert.doesNotMatch(tpl, /SimulatedBadge|>\s*Simulated\s*</, `${dir}${file}`)
    }
  }
})
