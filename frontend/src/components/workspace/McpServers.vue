<template>
  <div class="mm-mcp">
    <div class="mm-conn-section-head">
      <div>
        <h2>{{ heading }}</h2>
        <p>Add a remote MCP server, check its tools, then choose which read-only tools chat may use.</p>
      </div>
      <Button size="sm" @click="openAdd()"><Plus />Add MCP server</Button>
    </div>
    <p class="ws-sr-only" role="status" aria-live="polite">{{ announce }}</p>
    <LoadingSkeleton v-if="loading && !loaded" :lines="3" label="Loading your MCP servers" />
    <div v-else-if="error && !loaded" class="ms-alert" role="alert">
      <CircleAlert :size="16" aria-hidden="true" />
      <span>{{ error }}</span>
      <Button variant="outline" size="sm" :disabled="loading" @click="load">Try again</Button>
    </div>
    <template v-else>
    <div v-if="error" class="ms-alert" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>{{ error }}</span><Button variant="ghost" size="sm" @click="error = ''">Dismiss</Button></div>
    <div v-if="!connectors.length" class="mm-empty ms-empty">
      <Plug aria-hidden="true" />
      <b>No MCP servers yet</b>
      <span>Add one by pasting its https address, or start from a preset.</span>
      <span class="ms-empty-actions"><Button variant="outline" size="sm" @click="openAdd('Meta Ads')"><BrandIcon brand="meta" :size="15" />Meta Ads</Button><Button variant="outline" size="sm" @click="openAdd('Google Analytics')"><BrandIcon brand="googleanalytics" :size="15" />Google Analytics</Button></span>
    </div>
    <div v-else class="mm-conn-list">
      <article v-for="c in connectors" :key="c.id" class="mm-conn-card" :aria-labelledby="`mcp-${c.id}-name`">
        <div class="mm-conn-card-top">
          <span class="mm-conn-icon"><BrandIcon v-if="brandOf(c)" :brand="brandOf(c)" :size="20" /><Plug v-else aria-hidden="true" /></span>
          <div class="mm-conn-body">
            <div class="mm-conn-title"><h3 :id="`mcp-${c.id}-name`">{{ c.name }}</h3><span class="mm-badge" :class="connectorStatus(c).tone">{{ connectorStatus(c).label }}</span></div>
            <p class="mm-conn-meta">{{ transportLabel() }} · {{ c.checked_at ? `checked ${relativeTime(c.checked_at)}` : 'never checked' }}<template v-if="c.status === 'connected'"> · {{ c.tools.length }} {{ c.tools.length === 1 ? 'tool' : 'tools' }}, {{ allowedCount(c) }} on in chat</template></p>
            <p class="mm-conn-meta mm-mono">{{ c.url }}</p>
            <p v-if="authLine(c).text" class="mm-conn-meta mp-auth-line"><KeyRound :size="13" aria-hidden="true" />{{ authLine(c).text }}</p>
            <p v-if="c.error && c.status !== 'connected' && !(c.auth?.type === 'oauth' && ['auth_required', 'expired'].includes(c.status))" class="mm-conn-error">{{ c.error }}</p>
          </div>
        </div>
        <div class="mm-conn-actions">
          <span class="ms-switch-row"><SwitchRoot :id="`mcp-${c.id}-chat`" class="ms-switch" :model-value="c.enabled" :disabled="busy === c.id" @update:model-value="value => patch(c, { enabled: value })"><SwitchThumb class="ms-thumb" /></SwitchRoot><label :for="`mcp-${c.id}-chat`">Use in chat</label></span>
          <span class="spacer"></span>
          <Button v-if="authLine(c).action" size="sm" class="mp-primary" :disabled="!!busy" @click="signInFromList(c)"><LoaderCircle v-if="busy === `signin:${c.id}`" class="mm-spin" />{{ busy === `signin:${c.id}` ? 'Waiting…' : authLine(c).action }}</Button>
          <Button variant="outline" size="sm" class="mp-secondary" :disabled="!!busy" @click="discover(c)"><LoaderCircle v-if="busy === `check:${c.id}`" class="mm-spin" />{{ busy === `check:${c.id}` ? 'Testing…' : 'Test' }}</Button>
          <Button variant="ghost" size="sm" @click="openEdit(c)"><Pencil />Edit</Button>
          <Button v-if="confirming !== c.id" variant="ghost" size="sm" @click="confirming = c.id"><Trash2 />Remove</Button>
          <span v-else class="mm-confirm" role="group" :aria-label="`Remove ${c.name}?`"><span>Remove {{ c.name }}?</span><Button variant="destructive" size="sm" @click="remove(c)">Remove</Button><Button variant="ghost" size="sm" @click="confirming = ''">Keep</Button></span>
          <Button v-if="c.tools.length" variant="ghost" size="sm" :aria-expanded="open.includes(c.id)" :aria-controls="`mcp-${c.id}-tools`" @click="toggleOpen(c.id)"><ChevronDown :class="{ 'mm-rot': open.includes(c.id) }" />Tools ({{ c.tools.length }})</Button>
        </div>
        <div v-if="open.includes(c.id) && c.tools.length" :id="`mcp-${c.id}-tools`" class="mm-tools">
          <input v-if="c.tools.length > 6" v-model="toolSearch[c.id]" type="search" :aria-label="`Search tools in ${c.name}`" placeholder="Search tools" />
          <div v-for="tool in visibleTools(c)" :key="tool.name" class="mm-tool">
            <SwitchRoot class="ms-switch ms-tool-switch" :model-value="c.allowed_tools.includes(tool.name)" :aria-label="`Allow ${tool.name} in chat`" :disabled="!toolHint(tool).usable || busy === c.id" @update:model-value="toggleTool(c, tool.name)"><SwitchThumb class="ms-thumb" /></SwitchRoot>
            <div><b>{{ tool.name }}</b><small v-if="tool.description">{{ tool.description }}</small><span class="mm-badge" :class="toolHint(tool).usable ? 'ok' : 'idle'">{{ toolHint(tool).label }}</span><small v-if="!toolHint(tool).usable">Chat can only use tools the server marks read-only.</small></div>
          </div>
          <p v-if="!visibleTools(c).length" class="mm-conn-help">No tools match.</p>
          <p v-if="c.tools_truncated" class="mm-conn-help">This server has more tools than we list. Only the ones shown can be used.</p>
        </div>
      </article>
    </div>
    </template>

    <Dialog :open="dialogOpen" @update:open="dialogOpen = $event">
      <DialogContent class="ws-overlay mm-mcp-dialog" :data-theme="theme">
        <DialogHeader><DialogTitle>{{ editing && !addedHere ? `Edit ${draft.name || 'server'}` : 'Add MCP server' }}</DialogTitle><DialogDescription>Paste the server's https address, test it, then sign in or save.</DialogDescription></DialogHeader>
        <form class="mm-form mp-form" novalidate @submit.prevent="primaryClick">
          <div v-if="!editing || addedHere" class="mp-presets" role="group" aria-labelledby="mp-presets-label">
            <span id="mp-presets-label" class="mp-label">Quick start</span>
            <div class="mp-chips">
              <button v-for="p in MCP_PRESETS" :key="p.id" type="button" class="mp-chip" :aria-pressed="presetId === p.id" :disabled="!!busy" @click="preset(p.id)"><BrandIcon :brand="p.brand" :size="14" />{{ p.name }}</button>
            </div>
          </div>
          <p v-if="activePreset" class="mp-preset-line">
            <BrandIcon :brand="activePreset.brand" :size="14" /><span>{{ activePreset.name }}</span>
            <InfoTip :label="`About ${activePreset.name}`" :theme="theme"><p>{{ activePreset.tip }}</p><p><a :href="activePreset.docs" target="_blank" rel="noopener noreferrer">{{ activePreset.name }} setup guide<span class="ws-sr-only"> (opens in a new tab)</span> ↗</a></p></InfoTip>
          </p>
          <label class="mm-field">Name<input v-model="draft.name" class="mm-input" maxlength="100" autocomplete="off" placeholder="For example: Ads account" :aria-invalid="!!shownErrors.name" :aria-describedby="shownErrors.name ? 'mcp-name-err' : undefined" @blur="touched.name = true" /><small v-if="shownErrors.name" id="mcp-name-err" class="err">{{ shownErrors.name }}</small></label>
          <div class="mm-field">
            <span class="mp-label-row"><label for="mcp-url">Server address</label><InfoTip label="About the server address" :theme="theme"><p>A public https address that speaks MCP over Streamable HTTP. Servers that only run on your computer (stdio) cannot be added here.</p></InfoTip></span>
            <input id="mcp-url" v-model="draft.url" class="mm-input" type="url" inputmode="url" autocomplete="off" spellcheck="false" placeholder="https://your-server.example/mcp" :aria-invalid="!!shownErrors.url" :aria-describedby="shownErrors.url ? 'mcp-url-err' : undefined" @blur="touched.url = true" />
            <small v-if="shownErrors.url" id="mcp-url-err" class="err">{{ shownErrors.url }}</small>
          </div>

          <section v-if="need.type === 'oauth' && !useToken" class="mp-auth" aria-labelledby="mp-auth-title">
            <div class="mp-auth-head">
              <span class="mp-auth-icon"><BrandIcon v-if="activePreset" :brand="activePreset.brand" :size="18" /><KeyRound v-else :size="16" aria-hidden="true" /></span>
              <div class="mp-auth-text">
                <b id="mp-auth-title">{{ need.signedIn ? (need.account ? `Signed in as ${need.account}` : `Signed in with ${need.provider}`) : expired ? 'Sign-in expired' : `Sign in with ${need.provider}` }}</b>
                <span v-if="!need.signedIn">{{ expired ? 'Reconnect to keep using this server.' : need.usable === false ? need.error : need.issuerHost ? `Opens ${need.issuerHost} in a sign-in window.` : 'Opens a sign-in window. MarketMirror never sees your password.' }}</span>
              </div>
              <Button v-if="need.signedIn && editing" type="button" variant="ghost" size="sm" :disabled="!!busy" @click="signOut">Sign out</Button>
            </div>
            <div v-if="need.needsClientId && !need.signedIn" class="mp-client">
              <div class="mm-field">
                <span class="mp-label-row"><label for="mcp-client-id">Client ID</label><InfoTip label="About the client ID" :theme="theme"><p>{{ need.provider }} only signs in apps registered with it. Create an app in its developer settings, add the redirect address below, then paste the app's client ID.</p><p v-if="activePreset"><a :href="activePreset.docs" target="_blank" rel="noopener noreferrer">Setup guide<span class="ws-sr-only"> (opens in a new tab)</span> ↗</a></p></InfoTip></span>
                <input id="mcp-client-id" v-model="clientId" class="mm-input" autocomplete="off" spellcheck="false" :placeholder="savedClientId ? '' : 'From your app settings'" />
              </div>
              <div class="mm-field">
                <span class="mp-label-row"><label for="mcp-client-secret">Client secret <small>(if the app has one)</small></label></span>
                <div class="mm-secret"><input id="mcp-client-secret" v-model="clientSecret" class="mm-input" :type="showSecret ? 'text' : 'password'" autocomplete="new-password" spellcheck="false" :placeholder="savedClientSecret ? 'Saved. Leave blank to keep it' : ''" /><Button type="button" variant="outline" size="sm" class="mp-secondary" :aria-pressed="showSecret" :aria-label="showSecret ? 'Hide client secret' : 'Show client secret'" @click="showSecret = !showSecret"><EyeOff v-if="showSecret" /><Eye v-else /></Button></div>
              </div>
              <div class="mm-field">
                <span class="mp-label-row"><label for="mcp-redirect">Redirect address</label><InfoTip label="About the redirect address" :theme="theme"><p>Add this exact address to the app's allowed redirect URLs. The sign-in window returns here.</p></InfoTip></span>
                <div class="mm-secret"><input id="mcp-redirect" class="mm-input mm-mono" :value="redirectUri" readonly placeholder="Test the server to get this address" @focus="$event.target.select()" /><Button type="button" variant="outline" size="sm" class="mp-secondary" :disabled="!redirectUri" @click="copyRedirect"><Check v-if="copied" /><Copy v-else />{{ copied ? 'Copied' : 'Copy' }}</Button></div>
              </div>
            </div>
            <div v-if="trustAsk" class="mp-trust" role="group" aria-labelledby="mp-trust-title">
              <b id="mp-trust-title">{{ trustPrompt(trustAsk).title }}</b>
              <span>{{ trustPrompt(trustAsk).body }}</span>
              <div v-if="!trustConfirm" class="mp-trust-actions"><Button type="button" variant="outline" size="sm" class="mp-secondary" :disabled="!!busy" @click="trustConfirm = true">Trust this sign-in service</Button><Button type="button" variant="ghost" size="sm" @click="cancelTrust">Not now</Button></div>
              <div v-else class="mp-trust-actions" role="group" :aria-label="trustPrompt(trustAsk).confirm"><span class="mp-trust-q">{{ trustPrompt(trustAsk).confirm }}</span><Button type="button" size="sm" class="mp-primary" :disabled="!!busy" @click="trustAndSignIn">Trust and sign in</Button><Button type="button" variant="ghost" size="sm" @click="cancelTrust">Cancel</Button></div>
            </div>
            <p v-if="signin.url" class="mp-blocked">The sign-in window was blocked. <a :href="signin.url" target="_blank" rel="noopener">Open the sign-in page<span class="ws-sr-only"> (opens in a new tab)</span> ↗</a></p>
          </section>

          <div v-if="showTokenField" class="mm-field">
            <span class="mp-label-row"><label for="mcp-token">Access token</label><InfoTip label="About the access token" :theme="theme"><p>Sent as a bearer token. It stays on this computer and is never shown again.</p></InfoTip></span>
            <div class="mm-secret"><input id="mcp-token" v-model="draft.token" class="mm-input" :type="showToken ? 'text' : 'password'" autocomplete="new-password" spellcheck="false" :placeholder="editing && savedToken ? 'Saved. Leave blank to keep it' : 'Paste the token'" /><Button type="button" variant="outline" size="sm" class="mp-secondary" :aria-pressed="showToken" :aria-label="showToken ? 'Hide token' : 'Show token'" @click="showToken = !showToken"><EyeOff v-if="showToken" /><Eye v-else /></Button></div>
            <span v-if="editing && savedToken" class="ms-switch-row ms-check"><SwitchRoot id="mcp-clear-token" v-model="clearToken" class="ms-switch"><SwitchThumb class="ms-thumb" /></SwitchRoot><label for="mcp-clear-token">Remove the saved token</label></span>
          </div>
          <button v-if="tokenToggle" type="button" class="mp-link" @click="useToken = !useToken">{{ useToken ? `Sign in with ${need.provider} instead` : 'Use an access token instead' }}</button>

          <details class="mm-advanced">
            <summary><ChevronRight aria-hidden="true" />Advanced</summary>
            <div class="mp-advanced">
              <fieldset class="mp-headers">
                <legend class="mp-label-row"><span>Custom headers</span><InfoTip label="About custom headers" :theme="theme"><p>Extra headers sent with every request, such as an API key header. Values are kept like tokens: on this computer, never shown again, and only sent to this address.</p></InfoTip></legend>
                <div v-for="(row, i) in headerRows" :key="row.key" class="mp-header-row">
                  <input v-model="row.name" class="mm-input" :aria-label="`Header ${i + 1} name`" placeholder="X-Api-Key" autocomplete="off" spellcheck="false" :aria-invalid="!!headerErrs[i]" :aria-describedby="headerErrs[i] ? `mp-h-${row.key}` : undefined" />
                  <input v-model="row.value" class="mm-input" type="password" :aria-label="`Header ${i + 1} value`" :placeholder="row.saved ? 'Saved. Leave blank to keep it' : 'Value'" autocomplete="new-password" spellcheck="false" :aria-invalid="!!headerErrs[i]" />
                  <Button type="button" variant="ghost" size="icon-sm" :aria-label="`Remove header ${row.name || i + 1}`" @click="removeHeader(i)"><X /></Button>
                  <small v-if="headerErrs[i]" :id="`mp-h-${row.key}`" class="err">{{ headerErrs[i] }}</small>
                </div>
                <Button type="button" variant="ghost" size="sm" class="mp-add" :disabled="headerRows.length >= 20" @click="addHeader"><Plus />Add header</Button>
              </fieldset>
              <label class="mm-field"><span class="mp-label-row"><span>Protocol version</span><InfoTip label="About the protocol version" :theme="theme"><p>Change this only if the server says it needs the older version.</p></InfoTip></span><select v-model="draft.protocol_version" class="mm-input"><option value="2025-11-25">2025-11-25 (newest)</option><option value="2025-06-18">2025-06-18</option></select></label>
            </div>
          </details>

          <div class="mp-status" role="status" aria-live="polite">
            <p v-if="busy === 'test'" class="mp-state"><LoaderCircle :size="14" class="mm-spin" aria-hidden="true" />Testing the connection…</p>
            <p v-else-if="busy === 'signin'" class="mp-state"><LoaderCircle :size="14" class="mm-spin" aria-hidden="true" />Waiting for you to finish signing in…</p>
            <p v-else-if="test?.status === 'connected'" class="mp-state ok"><CheckCircle2 :size="14" aria-hidden="true" />Connected{{ test.auth?.account ? ` as ${test.auth.account}` : '' }}. {{ test.tools.length }} {{ test.tools.length === 1 ? 'tool' : 'tools' }}, {{ test.tools.filter(t => t.read_only).length }} read-only.</p>
            <p v-else-if="need.type === 'oauth' && need.signedIn" class="mp-state ok"><CheckCircle2 :size="14" aria-hidden="true" />Signed in. Save to finish.</p>
            <p v-else-if="test && need.type === 'oauth' && !useToken" class="mp-state ws-sr-only"><KeyRound :size="14" aria-hidden="true" />{{ need.usable === false ? 'This server\'s sign-in cannot be used.' : `This server needs you to sign in with ${need.provider}.` }}</p>
            <p v-else-if="test" class="mp-state err"><CircleAlert :size="14" aria-hidden="true" />{{ test.error || 'The server did not answer.' }}</p>
            <p v-else-if="!activePreset || activePreset.auth !== 'self_hosted' || draft.url" class="mp-state idle">Test the server to see what it needs.</p>
          </div>
          <p v-if="dialogError" class="ms-alert ms-alert-tight" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>{{ dialogError }}</span></p>
          <DialogFooter class="mm-dialog-actions">
            <Button v-if="busy === 'signin'" type="button" variant="ghost" @click="cancelSignIn">Cancel</Button>
            <Button type="button" variant="outline" class="mp-secondary" :disabled="!!busy" @click="runTest">{{ test ? 'Test again' : 'Test connection' }}</Button>
            <Button type="submit" class="mp-primary" :disabled="primary.disabled"><LoaderCircle v-if="busy === 'save' || busy === 'signin'" class="mm-spin" /><LogIn v-else-if="primary.action === 'signin'" />{{ busy === 'signin' ? 'Signing in…' : primary.label }}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { SwitchRoot, SwitchThumb } from 'reka-ui'
import { Check, CheckCircle2, ChevronDown, ChevronRight, CircleAlert, Copy, Eye, EyeOff, KeyRound, LoaderCircle, LogIn, Pencil, Plug, Plus, Trash2, X } from 'lucide-vue-next'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '../ui/dialog'
import BrandIcon from '../BrandIcon.vue'
import InfoTip from './InfoTip.vue'
import LoadingSkeleton from './LoadingSkeleton.vue'
import { api } from '../../workspace/api.js'
import {
  MCP_PRESETS, activePresetFor, authLine, trustPrompt, authNeed, connectorStatus, headerErrors, headersBody, oauthMessage, presetByName, presetForUrl, primaryAction,
  relativeTime, tokenMoveError, toolHint, transportLabel, validateServerDraft
} from '../../workspace/connections.js'

defineProps({ theme: { type: String, default: 'light' }, heading: { type: String, default: 'Your MCP servers' } })
const emit = defineEmits(['changed'])
const connectors = ref([]), loading = ref(false), loaded = ref(false), error = ref(''), announce = ref(''), busy = ref(''), confirming = ref('')
const open = ref([]), toolSearch = reactive({})
const dialogOpen = ref(false), editing = ref(''), addedHere = ref(false), savedToken = ref(false), clearToken = ref(false), showToken = ref(false)
const draft = ref(blank()), touched = reactive({ name: false, url: false }), submitted = ref(false)
const test = ref(null), dialogError = ref(''), presetId = ref(''), savedUrl = ref(''), savedHeaders = ref([])
const headerRows = ref([]), clientId = ref(''), clientSecret = ref(''), showSecret = ref(false), useToken = ref(false), copied = ref(false)
const signin = reactive({ url: '', connector: '' })
// Set when sign-in needs the person to trust the sign-in service a pasted client ID would be sent to.
const trustAsk = ref(null), trustConfirm = ref(false)
let headerKey = 0, testRun = 0, popup = null, popupTimer = null, channel = null

function plainError(e) {
  const message = String(e?.message || '')
  return !message || /failed to fetch|networkerror|load failed|network request failed/i.test(message)
    ? 'Could not reach MarketMirror to load your MCP servers. Check that it is running, then try again.'
    : message
}
function blank() { return { name: '', url: '', token: '', protocol_version: '2025-11-25' } }
// Each sign-in service has its own callback path, so the address comes from the server's check.
const redirectUri = computed(() => need.value.redirectUri || '')
const errors = computed(() => validateServerDraft(draft.value))
const shownErrors = computed(() => ({ name: (touched.name || submitted.value) ? errors.value.name : '', url: (touched.url || submitted.value) ? errors.value.url : '' }))
const sameUrl = computed(() => !!editing.value && draft.value.url.trim() === savedUrl.value)
const current = computed(() => connectors.value.find(c => c.id === editing.value) || null)
const activePreset = computed(() => activePresetFor(presetId.value, draft.value.url))
const need = computed(() => authNeed({ test: test.value, connector: sameUrl.value ? current.value : null, preset: activePreset.value }))
const expired = computed(() => sameUrl.value && current.value?.status === 'expired')
const savedClientId = computed(() => sameUrl.value && current.value?.auth?.client_id_configured ? current.value.auth.client_id : '')
const savedClientSecret = computed(() => sameUrl.value && !!current.value?.auth?.client_secret_configured)
const headerErrs = computed(() => headerErrors(headerRows.value, sameUrl.value ? savedHeaders.value : []))
const tokenToggle = computed(() => need.value.type === 'oauth' && !need.value.signedIn && (activePreset.value?.tokenOk || !!test.value || useToken.value))
const showTokenField = computed(() => need.value.type === 'bearer' || useToken.value || (!!editing.value && savedToken.value && need.value.type !== 'oauth'))
const valid = computed(() => !Object.keys(errors.value).length && !Object.keys(headerErrs.value).length)
const primary = computed(() => {
  const action = primaryAction({ test: test.value, need: need.value, busy: busy.value, clientId: clientId.value || savedClientId.value,
    token: draft.value.token, useToken: useToken.value, valid: valid.value })
  // While the trust question is open, its own buttons are the way forward.
  return trustAsk.value ? { ...action, disabled: true } : action
})

// A change to what was tested drops the result. Saving (which blanks typed secrets it has stored) is not such a
// change, so the sign-in panel keeps its provider and redirect address while signing in.
let keepTest = false
watch(() => JSON.stringify([draft.value.url, draft.value.token, draft.value.protocol_version, clearToken.value, headerRows.value.map(r => [r.name, r.value])]),
  () => { if (!keepTest) { test.value = null; testRun++ } }, { flush: 'sync' })
watch(dialogOpen, value => { testRun++; if (!value) stopWatchingPopup() })

function brandOf(c) { return presetForUrl(c.url)?.brand || (/analytics/i.test(c.name) ? 'googleanalytics' : '') }
function allowedCount(c) { return c.tools.filter(t => t.read_only && c.allowed_tools.includes(t.name)).length }
function visibleTools(c) { const q = String(toolSearch[c.id] || '').trim().toLowerCase(); return c.tools.filter(t => `${t.name} ${t.description}`.toLowerCase().includes(q)) }
function toggleOpen(id) { open.value = open.value.includes(id) ? open.value.filter(x => x !== id) : [...open.value, id] }
function addHeader() { headerRows.value = [...headerRows.value, { key: ++headerKey, name: '', value: '', saved: false }] }
function removeHeader(i) { headerRows.value = headerRows.value.filter((_, index) => index !== i) }

async function load() {
  loading.value = true
  try { connectors.value = await api('/api/workspace/connectors'); error.value = ''; loaded.value = true }
  catch (e) { error.value = plainError(e) }
  finally { loading.value = false }
}
async function patch(c, body) {
  busy.value = c.id; error.value = ''
  try { await api(`/api/workspace/connectors/${c.id}`, { method: 'PATCH', body }); await load(); announce.value = 'enabled' in body ? `${c.name} ${body.enabled ? 'is on' : 'is off'} in chat.` : 'Tool choice saved.'; emit('changed') }
  catch (e) { const message = plainError(e); await load().catch(() => {}); error.value = message }
  finally { busy.value = '' }
}
function toggleTool(c, name) { const on = !c.allowed_tools.includes(name); patch(c, { allowed_tools: on ? [...c.allowed_tools, name] : c.allowed_tools.filter(t => t !== name) }) }
async function discover(c) {
  busy.value = `check:${c.id}`; error.value = ''
  try {
    const result = await api(`/api/workspace/connectors/${c.id}/discover`, { method: 'POST', body: {} })
    await load()
    announce.value = result.status === 'connected' ? `${c.name} connected. ${result.tools.length} tools found.` : `${c.name} could not connect.`
    if (result.status === 'connected' && !open.value.includes(c.id)) open.value = [...open.value, c.id]
    emit('changed')
  } catch (e) { error.value = plainError(e) }
  finally { busy.value = '' }
}
async function remove(c) {
  confirming.value = ''; error.value = ''
  try { await api(`/api/workspace/connectors/${c.id}`, { method: 'DELETE' }); await load(); announce.value = `${c.name} removed.`; emit('changed') }
  catch (e) { error.value = plainError(e) }
}

function reset() {
  Object.assign(touched, { name: false, url: false }); submitted.value = false; test.value = null; dialogError.value = ''; showToken.value = false
  clearToken.value = false; presetId.value = ''; headerRows.value = []; clientId.value = ''; clientSecret.value = ''; showSecret.value = false
  useToken.value = false; copied.value = false; signin.url = ''; addedHere.value = false; savedHeaders.value = []
  trustAsk.value = null; trustConfirm.value = false
}
function openAdd(name = '') { reset(); editing.value = ''; savedToken.value = false; savedUrl.value = ''; draft.value = blank(); if (name) preset(name); dialogOpen.value = true }
function openEdit(c) {
  reset(); editing.value = c.id; savedToken.value = !!c.token_configured; savedUrl.value = c.url
  draft.value = { name: c.name, url: c.url, token: '', protocol_version: c.protocol_version || '2025-11-25' }
  savedHeaders.value = c.header_names || []
  headerRows.value = savedHeaders.value.map(name => ({ key: ++headerKey, name, value: '', saved: true }))
  clientId.value = c.auth?.client_id || ''
  dialogOpen.value = true
}
function preset(name) {
  const p = presetByName(name)
  if (!p) return
  presetId.value = p.id
  draft.value = { ...draft.value, name: p.name, url: p.url, token: '' }
  useToken.value = false
}
async function copyRedirect() {
  try { await navigator.clipboard.writeText(redirectUri.value); copied.value = true; setTimeout(() => { copied.value = false }, 1600) }
  catch { dialogError.value = 'Copy did not work here. Select the address and copy it.' }
}

function testBody() {
  const body = { url: draft.value.url.trim(), protocol_version: draft.value.protocol_version }
  if (draft.value.token && !clearToken.value) body.token = draft.value.token
  if (headerRows.value.length || savedHeaders.value.length) body.headers = headersBody(headerRows.value)
  return body
}
async function runTest() {
  submitted.value = true; dialogError.value = ''
  if (errors.value.url || Object.keys(headerErrs.value).length) return
  busy.value = 'test'
  const run = ++testRun
  try {
    const query = editing.value && !clearToken.value ? `?connector=${encodeURIComponent(editing.value)}` : ''
    const result = await api(`/api/workspace/connectors/test${query}`, { method: 'POST', body: testBody() })
    if (run === testRun) { test.value = result; if (result.auth?.type === 'bearer') useToken.value = false }
  } catch (e) { if (run === testRun) dialogError.value = e.message }
  finally { if (busy.value === 'test') busy.value = '' }
}

// Save the dialog as it stands. Signing in saves first, so the tokens have a connector to belong to.
function saveBody(forSignIn = false) {
  const oauth = forSignIn || (need.value.type === 'oauth' && !useToken.value && !draft.value.token)
  const body = { name: draft.value.name.trim(), url: draft.value.url.trim(), protocol_version: draft.value.protocol_version }
  if (!oauth && draft.value.token) body.token = draft.value.token
  if (clearToken.value || (oauth && savedToken.value)) body.clear_token = true
  if (headerRows.value.length || savedHeaders.value.length) body.headers = headersBody(headerRows.value)
  body.auth_type = oauth ? 'oauth' : (draft.value.token || (savedToken.value && !clearToken.value)) ? 'bearer' : 'none'
  if (oauth && clientId.value.trim() && clientId.value.trim() !== savedClientId.value) body.oauth_client_id = clientId.value.trim()
  if (oauth && clientSecret.value) { body.oauth_client_secret = clientSecret.value; if (!body.oauth_client_id && clientId.value.trim()) body.oauth_client_id = clientId.value.trim() }
  return body
}
async function persist(forSignIn = false) {
  const saved = await api('/api/workspace/connectors' + (editing.value ? `/${editing.value}` : ''), { method: editing.value ? 'PATCH' : 'POST', body: saveBody(forSignIn) })
  if (!editing.value) addedHere.value = true
  editing.value = saved.id; savedUrl.value = saved.url; savedToken.value = !!saved.token_configured; savedHeaders.value = saved.header_names || []
  keepTest = true
  try {
    draft.value.token = ''; clientSecret.value = ''; clearToken.value = false
    headerRows.value = headerRows.value.map(r => ({ ...r, value: '', saved: true }))
  } finally { keepTest = false }
  return saved
}
function primaryClick() { return primary.value.action === 'signin' ? signIn() : save() }
async function save() {
  submitted.value = true; dialogError.value = ''
  const moved = tokenMoveError({ editing: !!editing.value, savedToken: savedToken.value, savedUrl: savedUrl.value, url: draft.value.url, token: draft.value.token, clearToken: clearToken.value })
  if (moved && !addedHere.value) { dialogError.value = moved; return }
  if (primary.value.disabled) return
  busy.value = 'save'
  try {
    const passed = test.value?.status === 'connected' || need.value.signedIn
    const saved = await persist()
    dialogOpen.value = false
    busy.value = ''
    if (passed) await discover(saved)
    else await load()
    announce.value = `${saved.name} saved.`
    emit('changed')
  } catch (e) { dialogError.value = e.message }
  finally { if (busy.value === 'save') busy.value = '' }
}

// ---- sign-in window -------------------------------------------------------------------------------------------
function openPopup() {
  // Opened in the click handler so the browser allows it; pointed at the provider once the server has the URL.
  const win = window.open('', 'mm-oauth', 'popup,width=520,height=720')
  if (win) { try { win.opener = null } catch { /* the callback reports through BroadcastChannel instead */ } }
  return win
}
function stopWatchingPopup() { if (popupTimer) clearInterval(popupTimer); popupTimer = null }
function watchPopup(id) {
  stopWatchingPopup()
  popupTimer = setInterval(async () => {
    if (popup && !popup.closed) return
    stopWatchingPopup()
    // Closed without a message (or the provider cut the window off): look at the saved state once.
    setTimeout(async () => { if (busy.value.startsWith('signin') && signin.connector === id) { await load(); busy.value = ''; announce.value = 'The sign-in window closed.' } }, 1500)
  }, 700)
}
// Returns the server's trust question instead of opening the provider when a pasted client ID needs it.
async function begin(id, win) {
  signin.connector = id; signin.url = ''
  const started = await api(`/api/workspace/connectors/${id}/oauth/start`, { method: 'POST', body: {} })
  if (started.trust_required) { try { win?.close() } catch { /* already gone */ } return started.trust_required }
  if (win && !win.closed) { win.location.href = started.authorization_url; popup = win; watchPopup(id) }
  else signin.url = started.authorization_url
  return null
}
function askTrust(question, id) {
  trustAsk.value = { ...question, connector: id }; trustConfirm.value = false; busy.value = ''
  announce.value = trustPrompt(question).body
}
function cancelTrust() { trustAsk.value = null; trustConfirm.value = false }
async function trustAndSignIn() {
  const question = trustAsk.value
  if (!question) return
  const win = openPopup()
  busy.value = 'signin'; dialogError.value = ''
  try {
    await api(`/api/workspace/connectors/${question.connector}/oauth/trust`, { method: 'POST', body: { issuer: question.issuer } })
    trustAsk.value = null; trustConfirm.value = false
    await load()
    const again = await begin(question.connector, win)
    if (again) askTrust(again, question.connector)
  } catch (e) { win?.close(); busy.value = ''; dialogError.value = e.message }
}
async function signIn() {
  submitted.value = true; dialogError.value = ''
  if (primary.value.disabled) return
  const win = openPopup()
  busy.value = 'signin'
  try {
    const saved = await persist(true)
    await load()
    const question = await begin(saved.id, win)
    if (question) askTrust(question, saved.id)
  } catch (e) { win?.close(); busy.value = ''; dialogError.value = e.message }
}
async function signInFromList(c) {
  if (c.auth?.type === 'oauth' && !c.auth?.client_id_configured && presetForUrl(c.url)?.auth === 'oauth_client') { openEdit(c); return }
  const win = openPopup()
  busy.value = `signin:${c.id}`; error.value = ''
  try {
    const question = await begin(c.id, win)
    if (question) { busy.value = ''; openEdit(c); askTrust(question, c.id) }
  } catch (e) {
    win?.close(); busy.value = ''
    if (/client ID/i.test(e.message)) openEdit(c)
    else error.value = plainError(e)
  }
}
function cancelSignIn() { stopWatchingPopup(); try { popup?.close() } catch { /* already gone */ } busy.value = ''; signin.url = '' }
async function signOut() {
  busy.value = 'signout'; dialogError.value = ''
  try { await api(`/api/workspace/connectors/${editing.value}/oauth/sign-out`, { method: 'POST', body: {} }); test.value = null; await load(); announce.value = 'Signed out.'; emit('changed') }
  catch (e) { dialogError.value = e.message }
  finally { busy.value = '' }
}
async function onResult(message) {
  if (!message || (message.connector !== signin.connector && !connectors.value.some(c => c.id === message.connector))) return
  stopWatchingPopup()
  await load()
  const row = connectors.value.find(c => c.id === message.connector)
  const inDialog = dialogOpen.value && editing.value === message.connector
  if (busy.value.startsWith('signin')) busy.value = ''
  signin.url = ''
  if (message.ok && row) {
    if (inDialog) test.value = { status: 'connected', error: null, tools: row.tools, auth: { type: 'oauth', signed_in: true, account: row.auth?.account, provider: row.auth?.provider } }
    announce.value = `${row.name}: ${message.message || 'signed in.'}`
    if (row.status === 'connected' && !open.value.includes(row.id)) open.value = [...open.value, row.id]
    emit('changed')
  } else if (inDialog) dialogError.value = message.message || 'Sign-in did not finish.'
  else error.value = message.message || 'Sign-in did not finish.'
}
function onWindowMessage(event) { onResult(oauthMessage(event, location.origin)) }
onMounted(() => {
  window.addEventListener('message', onWindowMessage)
  try { channel = new BroadcastChannel('mm-oauth'); channel.onmessage = event => onResult(oauthMessage({ data: event.data })) } catch { channel = null }
})
onBeforeUnmount(() => { window.removeEventListener('message', onWindowMessage); channel?.close(); stopWatchingPopup() })

load()
defineExpose({ openAdd, load, connectors })
</script>

<style scoped>
.mm-mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px !important; }
.mm-confirm { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--no); }
.mm-rot { transform: rotate(180deg); }
.mm-spin { animation: mm-spin 1s linear infinite; }
@keyframes mm-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .mm-spin { animation: none; } }
:global(.mm-mcp-dialog) { --mp-pad: 24px; width: min(560px, calc(100vw - 24px)); max-width: 560px !important; max-height: 90dvh; overflow-y: auto; padding: var(--mp-pad) !important; border-radius: 18px !important; }
:global(.mm-mcp-dialog [data-slot=dialog-title]) { font-size: 18px; font-weight: 600; letter-spacing: -.3px; }
:global(.mm-mcp-dialog [data-slot=dialog-description]) { font-size: 12.5px; color: var(--muted); }
/* The footer stays in view while the form scrolls. */
.mm-dialog-actions { position: sticky; bottom: calc(-1 * var(--mp-pad)); z-index: 1; gap: 8px; margin: 0 calc(-1 * var(--mp-pad)) calc(-1 * var(--mp-pad)); padding: 12px var(--mp-pad) var(--mp-pad); border-top: 1px solid var(--line); background: var(--panel); }
@media (max-width: 480px) { .mm-dialog-actions { flex-direction: column-reverse; } .mm-dialog-actions > * { width: 100%; } }

/* One primary action, one quiet secondary. Disabled looks disabled: flat grey, no tint. */
.mp-primary { background: var(--accent) !important; color: var(--panel) !important; border: 1px solid var(--accent) !important; font-weight: 600; }
.mp-primary:hover:not(:disabled) { background: color-mix(in srgb, var(--accent) 86%, var(--text)) !important; }
.mp-primary:disabled { background: color-mix(in srgb, var(--muted) 14%, var(--panel)) !important; border-color: var(--line) !important; color: var(--muted) !important; opacity: 1 !important; cursor: not-allowed; }
.mp-secondary { background: transparent !important; border: 1px solid var(--line) !important; color: var(--text) !important; box-shadow: none !important; }
.mp-secondary:hover:not(:disabled) { background: var(--panel-2) !important; }
.mp-secondary:disabled { color: var(--muted) !important; opacity: .7 !important; }
:is(.mp-primary, .mp-secondary):focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }

.mp-form { display: grid; gap: 14px; }
.mp-label { font-size: 12px; font-weight: 600; color: var(--muted); }
.mp-label-row { display: inline-flex; align-items: center; gap: 4px; }
.mp-label-row small { font-weight: 400; color: var(--muted); }
.mp-presets { display: grid; gap: 6px; }
.mp-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.mp-chip { display: inline-flex; align-items: center; gap: 6px; min-height: 30px; padding: 4px 10px; border: 1px solid var(--line); border-radius: 999px; background: transparent; color: var(--text); font: inherit; font-size: 12.5px; cursor: pointer; }
.mp-chip:hover:not(:disabled) { background: var(--panel-2); }
.mp-chip[aria-pressed='true'] { border-color: var(--accent); color: var(--accent); background: color-mix(in srgb, var(--accent) 8%, transparent); font-weight: 550; }
.mp-chip:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.mp-chip:disabled { opacity: .6; cursor: not-allowed; }
@media (pointer: coarse) { .mp-chip { min-height: 40px; } }
.mp-preset-line { display: flex; align-items: center; gap: 6px; margin: -4px 0 0; font-size: 12.5px; color: var(--muted); }

.mp-auth { display: grid; gap: 12px; padding: 12px; border: 1px solid var(--line); border-radius: 12px; }
.mp-auth-head { display: flex; align-items: center; gap: 10px; }
.mp-auth-icon { display: grid; place-items: center; width: 32px; height: 32px; flex-shrink: 0; border: 1px solid var(--line); border-radius: 9px; color: var(--muted); }
.mp-auth-text { display: grid; gap: 1px; flex: 1; min-width: 0; font-size: 13px; }
.mp-auth-text span { font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.mp-client { display: grid; gap: 12px; }
.mp-blocked { margin: 0; font-size: 12.5px; }
.mp-trust { display: grid; gap: 6px; padding: 10px 12px; border: 1px solid color-mix(in srgb, var(--accent) 40%, var(--line)); border-radius: 10px; font-size: 13px; }
.mp-trust > span { color: var(--muted); font-size: 12.5px; overflow-wrap: anywhere; }
.mp-trust-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.mp-trust-q { font-weight: 600; overflow-wrap: anywhere; }
.mp-blocked a, .mp-link { color: var(--accent); text-decoration: underline; text-underline-offset: 3px; }
.mp-link { justify-self: start; margin-top: -6px; padding: 4px 0; min-height: 0; border: 0; background: none; font: inherit; font-size: 12.5px; cursor: pointer; }
.mp-link:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
.mp-auth-line { display: flex; align-items: center; gap: 5px; }

.mp-advanced { display: grid; gap: 14px; padding: 4px 0 12px; }
.mp-headers { display: grid; gap: 8px; margin: 0; padding: 0; border: 0; min-width: 0; }
.mp-headers legend { padding: 0; margin-bottom: 6px; font-size: 13px; font-weight: 550; color: var(--text); }
.mp-header-row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.3fr) auto; gap: 6px; align-items: center; }
.mp-header-row small { grid-column: 1 / -1; font-size: 12px; }
.mp-header-row small.err { color: var(--no); }
.mp-add { justify-self: start; }
@media (max-width: 480px) { .mp-header-row { grid-template-columns: minmax(0, 1fr) auto; } .mp-header-row > input:nth-child(2) { grid-column: 1; grid-row: 2; } .mp-header-row > button { grid-row: 1 / span 2; grid-column: 2; } }

.mp-status:empty { display: none; }
.mp-state { display: flex; align-items: flex-start; gap: 6px; margin: 0; font-size: 12.5px; line-height: 1.5; color: var(--muted); }
.mp-state svg { flex-shrink: 0; margin-top: 2px; }
.mp-state.ok { color: var(--yes, #1f6b4f); }
.mp-state.err { color: var(--no); }
.mp-state.info { color: var(--text); }

/* Switch (reka-ui SwitchRoot): one look for "Use in chat", each tool and the token option. */
.ms-switch-row { display: inline-flex; align-items: center; gap: 10px; min-height: 32px; font-size: 13px; color: var(--text); }
.ms-switch-row label { cursor: pointer; }
.ms-switch { position: relative; display: inline-flex; flex-shrink: 0; align-items: center; width: 36px; height: 20px; min-height: 0 !important; padding: 2px; border: 0; border-radius: 999px; background: color-mix(in srgb, var(--muted) 42%, var(--line)); cursor: pointer; transition: background-color .15s; }
.ms-switch[data-state='checked'] { background: var(--accent); }
.ms-switch:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.ms-switch[data-disabled] { opacity: .5; cursor: not-allowed; }
.ms-thumb { display: block; width: 16px; height: 16px; border-radius: 50%; background: #fff; box-shadow: 0 1px 2px rgb(0 0 0 / 25%); transition: transform .15s; }
.ms-thumb[data-state='checked'] { transform: translateX(16px); }
:global([data-theme='dark'] .ms-thumb[data-state='checked']) { background: var(--primary-foreground, #2c2940); }
.ms-tool-switch { margin-top: 1px; }
.ms-check { font-size: 12.5px; color: var(--muted); }
@media (prefers-reduced-motion: reduce) { .ms-switch, .ms-thumb { transition: none; } }
@media (pointer: coarse) { .ms-switch-row { min-height: 44px; } }

/* Alerts: a plain message with an icon, and the way out next to it. */
.ms-alert { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; margin: 0 0 12px; padding: 10px 12px; border: 1px solid color-mix(in srgb, var(--no) 35%, var(--line)); border-radius: 10px; background: color-mix(in srgb, var(--no) 7%, var(--panel)); color: var(--text); font-size: 13px; line-height: 1.55; }
.ms-alert > svg { color: var(--no); flex-shrink: 0; }
.ms-alert > span { flex: 1; min-width: 180px; overflow-wrap: anywhere; }
.ms-alert-tight { margin: 0; }
.ms-empty { display: grid; justify-items: center; gap: 4px; }
.ms-empty svg { margin-bottom: 4px; }
.ms-empty b { margin-bottom: 0; }
.ms-empty-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 10px; }

/* Card actions on a phone: the switch gets its own row, the buttons share the next one. */
@media (max-width: 560px) {
  .mm-conn-actions .ms-switch-row { flex-basis: 100%; }
  .mm-conn-actions .spacer { display: none; }
}
@media (max-width: 560px) {
  :global(.mm-mcp-dialog) { --mp-pad: 16px; width: calc(100vw - 16px) !important; max-height: calc(100dvh - 16px) !important; padding: 20px var(--mp-pad) var(--mp-pad) !important; border-radius: 16px !important; }
}
</style>
