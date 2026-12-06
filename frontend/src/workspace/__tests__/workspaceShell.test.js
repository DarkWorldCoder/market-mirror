import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// The sidebar and chat shell live in .vue files; these checks read the source for review findings on #955.
const read = (path) => readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')
const shell = read('../../views/Workspace.vue')
const chat = read('../../components/workspace/ChatWorkspace.vue')

test('pinned chat rows can be renamed in place, like the other chats', () => {
  const pinned = shell.match(/<div v-for="c in pinnedChats"[\s\S]*?<\/div>\n/)?.[0] || ''
  assert.ok(/<form v-if="editingChat === c\.id"[^>]*@submit\.prevent="finishInlineRename"/.test(pinned), 'pinned rows render the inline rename form')
  assert.ok(/<RouterLink v-else /.test(pinned), 'the link gives way to the form while renaming')
  assert.ok(/ChatRowMenu v-if="canEdit && editingChat !== c\.id"/.test(pinned), 'the menu hides while renaming')
})

test('unpinning a chat leaves rename mode', () => {
  const toggle = shell.match(/function toggleChatPin\(chat\) \{[\s\S]*?\n\}/)?.[0] || ''
  assert.ok(/if \(editingChat\.value === chat\.id\) editingChat\.value = ''/.test(toggle))
})

test('the sidebar links to the Projects page whenever there is a project, and can create one', () => {
  const link = shell.match(/<RouterLink v-if="[^"]*" class="ws-show-all" to="\/workspace\/projects"/)?.[0] || ''
  assert.ok(link, 'a link to /workspace/projects exists')
  assert.ok(!/SIDEBAR_LIMIT/.test(link), 'the link does not depend on having more than the sidebar limit')
  assert.ok(/aria-label="Create project"[^>]*@click="createProject"/.test(shell), 'the Projects heading keeps a create button')
})

test('the shell Settings dialog has no handler for an event it never emits', () => {
  assert.ok(!/<WorkspaceSettings[^>]*@models=/.test(shell))
})

test('retitling a chat after the run list loads changes only its title, and never for viewers', () => {
  const watcher = chat.match(/watch\(\(\) => props\.runs, \(\) => \{[\s\S]*?\n\}\)/)?.[0] || ''
  assert.ok(watcher, 'the runs watcher exists')
  assert.ok(/if \(!canEdit\.value/.test(watcher), 'viewers are skipped')
  assert.ok(!/persist\(\)/.test(watcher), 'no persist(): it would bump updated and send a sync PUT')
  assert.ok(!/updated/.test(watcher.replace(/\/\/.*$/gm, '').replace(/mm-chats-updated/g, '')), 'updated is left alone')
})
