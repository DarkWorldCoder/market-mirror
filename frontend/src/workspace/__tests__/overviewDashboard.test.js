import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

test('the overview imports every chart helper it calls (OV1 regression: palette was never imported)', () => {
  const source = readFileSync(fileURLToPath(new URL('../../components/workspace/WorkspaceOverview.vue', import.meta.url)), 'utf8')
  const script = source.slice(source.indexOf('<script setup>'), source.indexOf('</script>'))
  for (const name of ['palette', 'decisionChartOption']) {
    if (new RegExp(`\\b${name}\\(`).test(script)) {
      assert.match(script, new RegExp(`import \\{[^}]*\\b${name}\\b[^}]*\\} from`), `${name} is called but not imported`)
    }
  }
})
