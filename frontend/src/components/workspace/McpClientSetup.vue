<template>
  <div class="mm-clients">
    <div class="mm-conn-section-head">
      <div>
        <h2>Use MarketMirror in your AI apps</h2>
        <p>Add MarketMirror's MCP server to Claude, Cursor or another app, then ask it to test ads, prices or a pitch from there.</p>
      </div>
    </div>
    <LoadingSkeleton v-if="!setup && !error" :lines="3" label="Building the setup for this computer" />
    <div v-else-if="error" class="cs-alert" role="alert">
      <CircleAlert :size="16" aria-hidden="true" />
      <span>{{ error }}</span>
      <Button variant="outline" size="sm" @click="load">Try again</Button>
    </div>
    <template v-else>
      <div v-if="!setup.server_found" class="cs-alert" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>The MCP server file was not found at <code class="mm-path">{{ setup.server_path_display || setup.server_path }}</code>. The setup below will not work until it is there.</span></div>
      <TabsRoot v-model="active" activation-mode="automatic">
        <TabsList class="cs-tabs" aria-label="AI app">
          <TabsTrigger v-for="c in setup.clients" :key="c.id" :value="c.id" class="cs-tab">{{ c.label }}</TabsTrigger>
        </TabsList>
        <TabsContent v-for="c in setup.clients" :key="c.id" :value="c.id" class="mm-conn-card cs-panel">
          <p class="mm-steps"><b>{{ c.format === 'shell' ? 'Run in:' : 'Add to:' }}</b> <code>{{ c.where }}</code><br />{{ c.steps }}</p>
          <figure class="mm-code cs-code"><pre tabindex="0" :aria-label="`${c.label} setup`"><code>{{ c.display || c.snippet }}</code></pre><Button variant="outline" size="sm" @click="copy(c.snippet, c.id)"><Check v-if="copied === c.id" /><Copy v-else />{{ copied === c.id ? 'Copied' : 'Copy' }}</Button></figure>
          <p class="mm-conn-help cs-after">This starts MarketMirror from <code class="mm-path">{{ setup.home_display || setup.home }}</code> each time the app needs it. <span v-if="(c.display || c.snippet) !== c.snippet">Your home folder shows as ~ here; Copy puts in the full path the app needs.</span></p>
        </TabsContent>
      </TabsRoot>
      <details class="mm-advanced mm-http">
        <summary><ChevronRight aria-hidden="true" />Connect over HTTP instead</summary>
        <div>
          <p class="mm-conn-help">For apps that take a URL. Make a file holding a long random token (24 characters or more) that only you can read, start the server with it, then give the app the address and token.</p>
          <p class="mm-field cs-step">1. Start the server</p>
          <figure class="mm-code cs-code"><pre tabindex="0" aria-label="Command to start the HTTP server"><code>{{ setup.http.start_display || setup.http.start }}</code></pre><Button variant="outline" size="sm" @click="copy(setup.http.start, 'http-start')"><Check v-if="copied === 'http-start'" /><Copy v-else />{{ copied === 'http-start' ? 'Copied' : 'Copy' }}</Button></figure>
          <p class="mm-field cs-step">2. Add it to your app</p>
          <figure class="mm-code cs-code"><pre tabindex="0" aria-label="App setup for the HTTP server"><code>{{ setup.http.snippet }}</code></pre><Button variant="outline" size="sm" @click="copy(setup.http.snippet, 'http-json')"><Check v-if="copied === 'http-json'" /><Copy v-else />{{ copied === 'http-json' ? 'Copied' : 'Copy' }}</Button></figure>
          <p class="mm-field cs-step">Or, in Claude Code</p>
          <figure class="mm-code cs-code"><pre tabindex="0" aria-label="Claude Code command for the HTTP server"><code>{{ setup.http.claude_code }}</code></pre><Button variant="outline" size="sm" @click="copy(setup.http.claude_code, 'http-cc')"><Check v-if="copied === 'http-cc'" /><Copy v-else />{{ copied === 'http-cc' ? 'Copied' : 'Copy' }}</Button></figure>
          <p class="mm-conn-help">{{ setup.http.note }} Replace the parts in angle brackets with your own file path and token.</p>
        </div>
      </details>
      <p class="ws-sr-only" role="status" aria-live="polite">{{ copied ? 'Copied to the clipboard.' : '' }}</p>
    </template>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import { Check, ChevronRight, CircleAlert, Copy } from 'lucide-vue-next'
import { Button } from '../ui/button'
import LoadingSkeleton from './LoadingSkeleton.vue'
import { api } from '../../workspace/api.js'

const setup = ref(null), error = ref(''), active = ref('claude-desktop'), copied = ref('')
// A failed fetch says "Failed to fetch"; say what happened in plain words instead.
function plainError(e) {
  const message = String(e?.message || '')
  return !message || /failed to fetch|networkerror|load failed|network request failed/i.test(message)
    ? 'Could not reach MarketMirror to build the setup. Check that it is running, then try again.'
    : message
}
async function load() {
  error.value = ''
  try { setup.value = await api('/api/workspace/mcp-setup') } catch (e) { error.value = plainError(e) }
}
// Keep the chosen app valid when the list arrives without the default.
watch(setup, value => { if (value?.clients?.length && !value.clients.some(c => c.id === active.value)) active.value = value.clients[0].id })
async function copy(text, id) {
  try { await navigator.clipboard.writeText(text) }
  catch {
    const area = document.createElement('textarea'); area.value = text; area.setAttribute('readonly', ''); area.style.position = 'fixed'; area.style.opacity = '0'
    document.body.appendChild(area); area.select(); try { document.execCommand('copy') } finally { area.remove() }
  }
  copied.value = id
  setTimeout(() => { if (copied.value === id) copied.value = '' }, 1800)
}
load()
</script>

<style scoped>
.mm-http { margin-top: 14px; }
.mm-path { font-size: 12px; overflow-wrap: anywhere; }
.cs-alert { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; margin: 0 0 12px; padding: 10px 12px; border: 1px solid color-mix(in srgb, var(--no) 35%, var(--line)); border-radius: 10px; background: color-mix(in srgb, var(--no) 7%, var(--panel)); color: var(--text); font-size: 13px; line-height: 1.55; }
.cs-alert > svg { color: var(--no); flex-shrink: 0; }
.cs-alert > span { flex: 1; min-width: 200px; overflow-wrap: anywhere; }

/* Sub-tabs inside a panel: underline style, one level below the page's segmented tabs. */
.cs-tabs { display: flex; gap: 4px; max-width: 100%; margin: 0 0 12px; border-bottom: 1px solid var(--line); overflow-x: auto; scrollbar-width: none; }
.cs-tabs::-webkit-scrollbar { display: none; }
.cs-tab { position: relative; flex-shrink: 0; min-height: 38px; padding: 0 12px; border: 0; background: transparent; color: var(--muted); font-size: 13px; font-weight: 500; white-space: nowrap; cursor: pointer; }
.cs-tab:hover { color: var(--text); }
.cs-tab[data-state='active'] { color: var(--text); font-weight: 600; }
.cs-tab[data-state='active']::after { content: ''; position: absolute; left: 8px; right: 8px; bottom: -1px; height: 2px; border-radius: 2px; background: var(--accent); }
.cs-tab:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; border-radius: 6px; }
.cs-panel:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
@media (pointer: coarse) { .cs-tab { min-height: 44px; } }

/* Code blocks: long paths wrap instead of hiding off the side, and the block takes focus so a keyboard can scroll it. */
.cs-code pre { white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }
.cs-code pre:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 10px; }
.cs-after { margin-top: 10px; }
.cs-step { margin: 0; }
@media (max-width: 520px) {
  /* the Copy button moves under the code so the code gets the full width */
  .cs-code { display: grid; }
  .cs-code pre { padding-right: 14px; }
  .cs-code > button { position: static; justify-self: end; margin: 0 8px 8px; }
}
</style>
