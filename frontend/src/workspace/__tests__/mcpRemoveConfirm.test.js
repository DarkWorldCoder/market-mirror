import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { parse } from 'vue/compiler-sfc'

// Vue compiler AST node types (ELEMENT, TEXT, INTERPOLATION).
const NodeTypes = { ELEMENT: 1, TEXT: 2, INTERPOLATION: 5 }

const file = fileURLToPath(new URL('../../components/workspace/McpServers.vue', import.meta.url))
const { descriptor } = parse(readFileSync(file, 'utf8'))
const template = descriptor.template.ast

// Walk the template AST and return every element node that matches.
function elements(node, out = []) {
  if (!node) return out
  if (node.type === NodeTypes.ELEMENT) out.push(node)
  for (const child of node.children || []) elements(child, out)
  return out
}
const text = (node) => (node.children || []).map((c) =>
  c.type === NodeTypes.TEXT ? c.content
    : c.type === NodeTypes.INTERPOLATION ? `{{ ${c.content.content} }}`
    : text(c)).join('')
const prop = (node, name) => node.props.find((p) => p.name === name)
const onClick = (node) => {
  const p = node.props.find((x) => x.name === 'on' && x.arg?.content === 'click')
  return p?.exp?.content.trim() ?? ''
}

// The confirmation group is the element rendered when confirming === c.id.
const confirmGroup = elements(template).find((el) => el.tag === 'span' && prop(el, 'class')?.value?.content === 'mm-confirm')
const buttons = confirmGroup ? elements(confirmGroup).filter((el) => el.tag === 'Button') : []
const removeBtn = buttons.find((b) => text(b) === 'Remove')
const keepBtn = buttons.find((b) => text(b) === 'Keep')

test('Remove on an MCP server asks for confirmation that names the server', () => {
  assert.ok(confirmGroup, 'the Remove confirmation is rendered')
  const prompt = confirmGroup.children.find((c) => c.type === NodeTypes.ELEMENT && c.tag === 'span')
  assert.equal(text(prompt), 'Remove {{ c.name }}?', 'the visible prompt names the server')
})

test('Remove confirmation: Remove deletes the server it was asked about', () => {
  assert.ok(removeBtn, 'the confirming Remove button exists')
  assert.equal(onClick(removeBtn), 'remove(c)')
})

test('Remove confirmation: Keep leaves the server untouched', () => {
  assert.ok(keepBtn, 'the Keep button exists')
  assert.equal(onClick(keepBtn), "confirming = ''", 'Keep only clears the pending confirmation')
  assert.doesNotMatch(onClick(keepBtn), /remove/, 'Keep must not call remove()')
})
