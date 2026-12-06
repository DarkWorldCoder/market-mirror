import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { compileTemplate, parse } from '@vue/compiler-sfc'

const read = (name) => readFileSync(fileURLToPath(new URL(`../../components/workspace/${name}`, import.meta.url)), 'utf8')

// Compile a component's template the way Vite does, so the test sees what Vue will run.
function renderCode(name) {
  const { descriptor } = parse(read(name), { filename: name })
  const { code, errors } = compileTemplate({ source: descriptor.template.content, filename: name, id: 'test' })
  assert.deepEqual(errors, [], `${name} template must compile`)
  return code
}

test('Connect your tools: the MCP servers ref is a single component, not an array', () => {
  // A ref inside v-for compiles with ref_for: true and holds an array, so mcpList.value.openAdd would throw
  // and "Connect MCP" on the Meta Ads and Google Analytics rows would never open the dialog.
  const code = renderCode('ChatConnections.vue')
  // Vue writes ref_for: true just before the ref in the props object.
  const call = code.match(/_component_McpServers, \{[^}]*?ref: "mcpList"/)?.[0]
  assert.ok(call, 'McpServers keeps ref="mcpList"')
  assert.ok(!/ref_for/.test(call), 'the mcpList ref must not sit inside a v-for')
  assert.ok(!/<TabsContent[^>]*v-for/.test(read('ChatConnections.vue')), 'each TabsContent is written out by hand')
})

test('Connect your tools: Connect MCP switches to the MCP tab and opens the add dialog once the list has mounted', () => {
  const source = read('ChatConnections.vue')
  assert.match(source, /function preset\(name\)\{pendingPreset\.value=[^}]*tab\.value='mcp'\}/)
  assert.match(source, /watch\(\[mcpList,pendingPreset\],\(\[list,name\]\)=>\{if\(list&&name!==null\)\{pendingPreset\.value=null;list\.openAdd\(name\)\}\}/)
  assert.match(source, /<TabsContent value="mcp"[^>]*>[\s\S]*?<McpServers ref="mcpList"[\s\S]*?<\/TabsContent>/)
})

test('Connect your tools: the pending preset opens the dialog when the ref arrives, not before', async () => {
  // Run the component's own preset and watcher with Vue's reactivity, the MCP list mounting a moment later.
  const { ref, watch, nextTick } = await import('vue')
  const source = read('ChatConnections.vue')
  const lines = source.match(/const pendingPreset=ref\(null\)\nfunction preset[^\n]*\nwatch\(\[mcpList,pendingPreset\][^\n]*/)[0]
  const opened = []
  const mcpList = ref(null), tab = ref('data')
  const api = new Function('ref', 'watch', 'mcpList', 'tab', `${lines}\nreturn { preset, pendingPreset }`)(ref, watch, mcpList, tab)
  api.preset('Meta Ads')
  await nextTick()
  assert.equal(tab.value, 'mcp')
  assert.deepEqual(opened, [], 'nothing opens before McpServers mounts')
  mcpList.value = { openAdd: (name) => opened.push(name) }
  await nextTick(); await nextTick()
  assert.deepEqual(opened, ['Meta Ads'])
  assert.equal(api.pendingPreset.value, null)
})

test('Settings: the Advanced sections are not bound to field errors', () => {
  // A binding closes the section on the keystroke that makes the value valid, so the focused input vanishes.
  const source = read('WorkspaceSettings.vue')
  const details = source.match(/<details[^>]*>/g) || []
  assert.ok(details.length >= 2, 'the spending and decision engine sections have Advanced details')
  for (const tag of details) assert.ok(!/:open=|v-bind:open=/.test(tag), `no open binding on ${tag}`)
})

test('Settings: Save opens the section that holds the first field to fix, then focuses it', () => {
  const source = read('WorkspaceSettings.vue')
  const reveal = source.match(/async function revealField\(id\) \{[\s\S]*?\n\}/)?.[0] || ''
  assert.match(reveal, /closest\('details'\)/)
  assert.match(reveal, /details\.open = true/)
  assert.match(reveal, /\.focus\(\)/)
  const save = source.match(/async function save\(\) \{[\s\S]*?\n\}/)?.[0] || ''
  assert.match(save, /revealField\(/, 'save() reveals the field it asks you to fix')
})

test('Settings: revealField opens a closed section and focuses the input', async () => {
  // Run the function body from the component against a tiny stand-in for the page.
  const source = read('WorkspaceSettings.vue')
  const body = source.match(/async function revealField\(id\) \{([\s\S]*?)\n\}/)[1]
  const details = { open: false }
  let focused = false
  const input = { closest: (sel) => (sel === 'details' ? details : null), focus: () => { focused = true } }
  const document = { getElementById: (id) => (id === 'f-in' ? input : null) }
  const nextTick = () => Promise.resolve()
  const revealField = new Function('document', 'nextTick', `return async function (id) {${body}\n}`)(document, nextTick)
  await revealField('f-in')
  assert.equal(details.open, true)
  assert.equal(focused, true)
  await revealField('missing')
})
