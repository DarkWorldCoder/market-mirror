<script setup>
import { computed, nextTick, ref, useId, watch } from 'vue'
import { SwitchRoot, SwitchThumb, TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import { useRouter } from 'vue-router'
import { Brain, SlidersHorizontal, LoaderCircle, Check, ChevronRight, CircleAlert, Cpu, Wallet, Plug, ShieldCheck } from 'lucide-vue-next'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../ui/dialog'
import { Button } from '../ui/button'
import InfoHint from './InfoHint.vue'
import LoadingSkeleton from './LoadingSkeleton.vue'
import ModelCards from './ModelCards.vue'
import './modal-controls.css'
import { api } from '../../workspace/api'
import { formatMoney } from '../../workspace/format.js'
import { connectionsSummary, connectorStatus } from '../../workspace/connections.js'
import { changedSections } from '../../workspace/settingsChanges.js'

const props = defineProps({ open: Boolean, theme: { type: String, default: 'light' }, initialTab: { type: String, default: 'models' }, initialProvider: { type: String, default: '' } })
const emit = defineEmits(['update:open', 'saved', 'connectors', 'models'])
const router = useRouter()
const tab = ref('models')
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const saved = ref(false)
const state = ref(null)
const cloudAccount = ref(null)
const modelSource = ref('byok')
const hostedRemaining = computed(() => cloudAccount.value?.hosted_model ? Math.max(0, Number(cloudAccount.value.hosted_model.limit_usd) - Number(cloudAccount.value.hosted_model.used_or_reserved_usd || 0)) : 0)
async function loadCloudAccount(){cloudAccount.value=null;modelSource.value='byok';try{const response=await fetch('/auth/session',{credentials:'same-origin',headers:{Accept:'application/json'}});if(!response.ok||!response.headers.get('content-type')?.includes('application/json'))return;const value=await response.json();if(value?.account&&typeof value.account.id==='string'&&value.account.id&&typeof value.account.email==='string'&&value.account.email&&typeof value.csrf==='string'&&value.csrf){const hosted=value.hosted_model;if(hosted&&!(typeof hosted.id==='string'&&hosted.id&&typeof hosted.label==='string'&&typeof hosted.limit_usd==='number'&&Number.isFinite(hosted.limit_usd)&&hosted.limit_usd>=0&&hosted.estimate===true))value.hosted_model=null;cloudAccount.value=value;modelSource.value=value.hosted_model&&state.value?.llm.model===value.hosted_model.id&&state.value?.llm.base_url?.includes('/hosted/v1')?'hosted':'byok'}}catch{}}
async function useHosted(){saving.value=true;error.value='';saved.value=false;try{const response=await fetch('/auth/use-hosted',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':cloudAccount.value.csrf,'X-MM-Workspace':cloudAccount.value.workspace?.id||''},body:'{}'});const value=await response.json();if(!response.ok||value.success!==true)throw new Error(value.error||'Could not select the MarketMirror model.');hydrate(await api('/api/workspace/settings'));await loadCloudAccount();saved.value=true;emit('saved',state.value)}catch(err){error.value=err.message}finally{saving.value=false}}
const spending = ref({ process_limit_usd: 0, input_price_usd_per_mtok: '', output_price_usd_per_mtok: '' })
const tabs = [
  { id: 'models', label: 'Models', icon: Cpu, help: 'Which AI model answers in chat and plays the simulated people.' },
  { id: 'spending', label: 'Spending', icon: Wallet, help: 'A ceiling on estimated model costs, so a run cannot surprise you.' },
  { id: 'memory', label: 'Memory', icon: Brain, help: 'Where simulated people keep what they read and did.' },
  { id: 'jev', label: 'Decision engine', icon: SlidersHorizontal, help: 'An outside model that labels reactions and scores survey answers.' },
  { id: 'connections', label: 'Connections', icon: Plug, help: 'MCP servers, data imports and MarketMirror in your other AI apps.' }
]
const current = computed(() => tabs.find(item => item.id === tab.value) || tabs[0])
// Sections saved with the shared Save button; Models and Connections save from their own cards.
const formTabs = ['spending', 'memory', 'jev']
const formId = useId()
const jevNumbers = [{ key: 'parallel', label: 'Parallel requests', min: 1, max: 32 }, { key: 'timeout', label: 'Timeout (seconds)', min: 5, max: 600 }, { key: 'retries', label: 'Retries', min: 0, max: 8 }]
// Field checks run on Save, then live while you fix them.
const submitted = ref(false)
function numberError(value, { min, max, optional = false, whole = false }) {
  if (value === '' || value === null || value === undefined) return optional ? '' : 'Enter a number.'
  const n = Number(value)
  if (!Number.isFinite(n)) return 'Enter a number.'
  if (whole && !Number.isInteger(n)) return 'Use a whole number.'
  if (n < min || n > max) return `Use a number from ${min} to ${max.toLocaleString('en-US')}.`
  return ''
}
const fieldErrors = computed(() => {
  if (!submitted.value) return {}
  const errors = {
    process_limit_usd: numberError(spending.value.process_limit_usd, { min: 0, max: 1000000 }),
    input_price_usd_per_mtok: numberError(spending.value.input_price_usd_per_mtok, { min: 0, max: 1000000, optional: true }),
    output_price_usd_per_mtok: numberError(spending.value.output_price_usd_per_mtok, { min: 0, max: 1000000, optional: true }),
    ...Object.fromEntries(jevNumbers.map(f => [f.key, numberError(jev.value[f.key], { min: f.min, max: f.max, whole: true })]))
  }
  return Object.fromEntries(Object.entries(errors).filter(([, message]) => message))
})
const sectionFields = { spending: ['process_limit_usd', 'input_price_usd_per_mtok', 'output_price_usd_per_mtok'], jev: jevNumbers.map(f => f.key), memory: [] }
const money = value => formatMoney(value)
const memory = ref({ backend: 'local', embeddings: false, extract_activity: false, cognee_url: '', zep_api_key: '' })
const jev = ref({ route: 'typesafe', model: '', parallel: 4, timeout: 60, retries: 3, labels: 'auto', ssr_engine: 'embeddings', api_key: '' })
const connectors = ref([]), models = ref([]), connectionsLoading = ref(false), connectionsError = ref(false)
const summary = computed(() => connectionsSummary(connectors.value, models.value))
async function loadConnections() {
  connectionsLoading.value = true
  const [c, m] = await Promise.allSettled([api('/api/workspace/connectors'), api('/api/workspace/models')])
  connectors.value = c.status === 'fulfilled' ? c.value : []
  models.value = m.status === 'fulfilled' ? m.value.models || [] : []
  connectionsError.value = c.status === 'rejected' && m.status === 'rejected'
  connectionsLoading.value = false
}
function hydrate(value) {
  state.value = value
  spending.value = { process_limit_usd: value.spending?.process_limit_usd || 0, input_price_usd_per_mtok: value.spending?.input_price_usd_per_mtok ?? '', output_price_usd_per_mtok: value.spending?.output_price_usd_per_mtok ?? '' }
  memory.value = { ...memory.value, ...value.memory, zep_api_key: '' }
  jev.value = { ...jev.value, ...value.jev, api_key: '' }
}
async function load() {
  loading.value = true; error.value = ''; saved.value = false
  try {
    hydrate(await api('/api/workspace/settings')); await loadCloudAccount()
    // A request to set up one provider opens your own keys, so ModelCards mounts and opens that provider's editor.
    const wanted = ({ anthropic: 'claude', compatible: 'custom' })[props.initialProvider] || props.initialProvider
    if (wanted && state.value?.llm?.providers?.some(item => item.id === wanted)) modelSource.value = 'byok'
  } catch (err) { error.value = err.message }
  finally { loading.value = false }
}
function choose(id) { tab.value = id; saved.value = false; error.value = ''; if (id === 'connections') loadConnections() }
watch(() => props.open, value => { if (value) submitted.value = false })
watch(() => props.open, value => { if (value) { choose(tabs.some(item => item.id === props.initialTab) ? props.initialTab : 'models'); load() } }, { immediate: true })
// Models save from their own cards; the other sections are edited per tab and saved together.
const unsaved = computed(() => changedSections({ models: { ...(state.value?.llm || {}), api_key: '' }, spending: spending.value, memory: memory.value, jev: jev.value }, state.value).filter(id => id !== 'models'))
function requestClose(value) {
  if (!value && unsaved.value.length && !confirm('Discard your unsaved settings changes?')) return
  emit('update:open', value)
}
function modelsSaved(value) { hydrate(value); emit('saved', value) }
function openConnections() { emit('update:open', false); emit('connectors'); router.push('/workspace/connectors') }
// Open the Advanced section that holds a field with a problem, then focus it. Opened here, once, on Save:
// a binding on <details> would close it again on the keystroke that makes the value valid.
async function revealField(id) {
  await nextTick(); await nextTick()
  const input = document.getElementById(id)
  const details = input?.closest('details')
  if (details && !details.open) details.open = true
  input?.focus()
}
async function save() {
  submitted.value = true; error.value = ''; saved.value = false
  // Check every section with changes; jump to the first one that needs a fix.
  const bad = unsaved.value.flatMap(id => sectionFields[id] || []).filter(key => fieldErrors.value[key])
  if (bad.length) {
    const section = Object.keys(sectionFields).find(id => sectionFields[id].includes(bad[0]))
    if (section !== tab.value) choose(section)
    error.value = bad.length === 1 ? 'Fix the highlighted field, then save.' : 'Fix the highlighted fields, then save.'
    revealField(`${formId}-${({ process_limit_usd: 'limit', input_price_usd_per_mtok: 'in', output_price_usd_per_mtok: 'out' })[bad[0]] || bad[0]}`)
    return
  }
  saving.value = true
  try {
    const bodies = {
      memory: { backend: memory.value.backend, embeddings: memory.value.embeddings, extract_activity: memory.value.extract_activity, ...(memory.value.backend === 'cognee' ? { cognee_url: memory.value.cognee_url } : {}), zep_api_key: memory.value.zep_api_key },
      jev: { route: jev.value.route, model: jev.value.model, parallel: Number(jev.value.parallel), timeout: Number(jev.value.timeout), retries: Number(jev.value.retries), labels: jev.value.labels, ssr_engine: jev.value.ssr_engine, api_key: jev.value.api_key },
      spending: { process_limit_usd: Number(spending.value.process_limit_usd), input_price_usd_per_mtok: spending.value.input_price_usd_per_mtok === '' ? null : Number(spending.value.input_price_usd_per_mtok), output_price_usd_per_mtok: spending.value.output_price_usd_per_mtok === '' ? null : Number(spending.value.output_price_usd_per_mtok) },
    }
    const changed = unsaved.value
    if (!changed.length) { saved.value = true; return }
    hydrate(await api('/api/workspace/settings', { method: 'PUT', body: Object.fromEntries(changed.map(id => [id, bodies[id]])) }))
    saved.value = true; emit('saved', state.value)
  } catch (err) { error.value = err.message }
  finally { saving.value = false }
}
</script>

<template>
  <Dialog :open="open" @update:open="requestClose">
    <DialogContent class="ws-overlay workspace-settings" :data-theme="theme">
      <DialogHeader class="settings-header">
        <DialogTitle>Settings</DialogTitle>
        <DialogDescription>Models, spending, memory and connections for this computer.</DialogDescription>
      </DialogHeader>
      <TabsRoot :model-value="tab" orientation="vertical" activation-mode="automatic" class="settings-body" @update:model-value="choose">
        <TabsList class="settings-tabs" aria-label="Settings sections">
          <TabsTrigger v-for="item in tabs" :key="item.id" :value="item.id" class="settings-tab" :data-settings-tab="item.id"><component :is="item.icon" :size="16" aria-hidden="true" /><span class="settings-tab-label">{{ item.label }}</span><template v-if="unsaved.includes(item.id)"><span class="settings-unsaved-dot" aria-hidden="true" /><span class="ws-sr-only">, unsaved changes</span></template></TabsTrigger>
        </TabsList>
        <label class="settings-tab-select"><span class="ws-sr-only">Settings section</span><select :value="tab" @change="choose($event.target.value)"><option v-for="item in tabs" :key="item.id" :value="item.id">{{ item.label }}{{ unsaved.includes(item.id) ? ' (unsaved)' : '' }}</option></select><ChevronRight :size="15" aria-hidden="true" /></label>
        <div class="settings-pane">
          <TabsContent v-for="item in tabs" :key="item.id" :value="item.id" class="settings-main">
            <div class="settings-intro"><h3>{{ current.label }}</h3><p>{{ current.help }}</p></div>
            <LoadingSkeleton v-if="loading" class="ws-dialog-skeleton" :lines="4" label="Loading your configuration" />
            <div v-else-if="!state" class="settings-alert" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>{{ error || 'Could not load your settings.' }}</span><Button variant="outline" size="sm" @click="load">Try again</Button></div>

            <div v-else-if="tab === 'models'" class="settings-fields">
              <div v-if="cloudAccount" class="mm-conn-card settings-hosted-source"><div class="settings-account-line"><span>{{ cloudAccount.account.email }}</span><span class="settings-account-links"><a href="/team">Team</a><a href="/account">Account</a></span></div><div class="settings-source-options"><label v-if="cloudAccount.hosted_model"><input type="radio" name="model-source" :checked="modelSource === 'hosted'" @change="modelSource = 'hosted'" /><span>MarketMirror model</span></label><label><input type="radio" name="model-source" :checked="modelSource === 'byok'" @change="modelSource = 'byok'" /><span>Your API key / model</span></label></div><div v-if="modelSource === 'hosted' && cloudAccount.hosted_model" class="settings-help"><span>{{ cloudAccount.hosted_model.label }} · {{ money(hostedRemaining) }} estimated allowance left</span><InfoHint :theme="theme" label="MarketMirror model allowance">{{ money(cloudAccount.hosted_model.used_or_reserved_usd || 0) }} used or reserved of {{ money(cloudAccount.hosted_model.limit_usd) }}. This is an estimated usage allowance. Reservations may include pending or failed calls; it is not a billing balance or invoice.</InfoHint></div><Button v-if="modelSource === 'hosted' && cloudAccount.hosted_model" size="sm" class="settings-start" :disabled="saving" @click="useHosted">Use the MarketMirror model</Button></div>
              <ModelCards v-if="modelSource === 'byok'" :key="initialProvider" :state="state" :theme="theme" :initial-provider="initialProvider" @saved="modelsSaved" />
              <div v-if="error" class="settings-alert" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>{{ error }}</span></div>
            </div>

            <div v-else-if="tab === 'connections'" class="settings-fields">
              <LoadingSkeleton v-if="connectionsLoading && !connectors.length" :lines="2" label="Checking connections" />
              <template v-else>
                <div v-if="connectionsError" class="settings-alert" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>Could not load the connection status. Check that MarketMirror is running.</span><Button variant="outline" size="sm" @click="loadConnections">Try again</Button></div>
                <div v-else class="settings-stats">
                  <div class="mm-conn-card"><small>MCP servers</small><strong>{{ summary.connected }} <span>of {{ summary.servers }} connected</span></strong><span v-if="summary.failing" class="mm-badge error">{{ summary.failing }} need attention</span><span v-else-if="summary.servers" class="mm-badge ok">All fine</span><span v-else class="mm-badge idle">None added</span></div>
                  <div class="mm-conn-card"><small>Tools on in chat</small><strong>{{ summary.toolsOn }}</strong><span class="mm-badge plain">Read-only only</span></div>
                  <div class="mm-conn-card"><small>Models ready</small><strong>{{ summary.modelsReady }}</strong><button type="button" class="settings-link" @click="choose('models')">See models</button></div>
                </div>
                <ul v-if="connectors.length" class="settings-conn-list">
                  <li v-for="c in connectors" :key="c.id"><span class="mm-conn-icon"><Plug :size="16" aria-hidden="true" /></span><span><b>{{ c.name }}</b><small>{{ c.tools.length }} {{ c.tools.length === 1 ? 'tool' : 'tools' }}{{ c.enabled ? ' · on in chat' : ' · off in chat' }}</small></span><span class="mm-badge" :class="connectorStatus(c).tone">{{ connectorStatus(c).label }}</span></li>
                </ul>
                <div class="mm-conn-card settings-conn-cta"><div><b>Manage connections</b><p class="mm-conn-help">Add MCP servers, test them, choose their tools, import analytics and ads, and add MarketMirror to Claude, Cursor and other apps.</p></div><Button @click="openConnections">Open Connections<ChevronRight :size="15" /></Button></div>
              </template>
            </div>

            <form v-else :id="formId" class="settings-form" novalidate @submit.prevent="save">
              <div v-if="tab === 'spending'" class="settings-fields">
                <div class="settings-stats">
                  <div class="mm-conn-card"><small>Spent since the app started</small><strong>{{ money(state.spending.process_spent_usd) }}</strong><span class="mm-conn-help">{{ state.spending.process_calls }} model {{ state.spending.process_calls === 1 ? 'call' : 'calls' }}</span></div>
                  <div class="mm-conn-card"><small>Current run budget</small><strong>{{ state.spending.run_cap ? money(state.spending.run_cap.spent_usd) + ' of ' + money(state.spending.run_cap.limit_usd) : 'None' }}</strong><span class="mm-conn-help">{{ state.spending.run_cap?.label || 'Set a budget when you start a test.' }}</span></div>
                </div>
                <div class="mm-conn-card settings-group">
                  <div class="mm-field"><label :for="`${formId}-limit`">Stop at this estimated spend (USD)</label><input :id="`${formId}-limit`" v-model="spending.process_limit_usd" class="mm-input" type="number" min="0" max="1000000" step="any" inputmode="decimal" :aria-invalid="!!fieldErrors.process_limit_usd" :aria-describedby="`${formId}-limit-help`" /><small v-if="fieldErrors.process_limit_usd" :id="`${formId}-limit-help`" class="err">{{ fieldErrors.process_limit_usd }}</small><small v-else :id="`${formId}-limit-help`">New model calls stop once the estimate reaches this. 0 means no limit. Resets when the app restarts.</small></div>
                  <div class="settings-help"><span>Calls already running can go slightly over.</span><InfoHint :theme="theme" label="How the limit works">{{ state.spending.enforcement }}</InfoHint></div>
                </div>
                <details class="mm-advanced"><summary><ChevronRight aria-hidden="true" />Advanced: prices used for the estimate</summary><div>
                  <p class="mm-conn-help">USD per million tokens. Leave blank to use the built-in price list for your model.</p>
                  <div class="settings-grid">
                    <div class="mm-field"><label :for="`${formId}-in`">Input tokens</label><input :id="`${formId}-in`" v-model="spending.input_price_usd_per_mtok" class="mm-input" type="number" min="0" max="1000000" step="any" inputmode="decimal" placeholder="Built-in price" :aria-invalid="!!fieldErrors.input_price_usd_per_mtok" :aria-describedby="fieldErrors.input_price_usd_per_mtok ? `${formId}-in-err` : undefined" /><small v-if="fieldErrors.input_price_usd_per_mtok" :id="`${formId}-in-err`" class="err">{{ fieldErrors.input_price_usd_per_mtok }}</small></div>
                    <div class="mm-field"><label :for="`${formId}-out`">Output tokens</label><input :id="`${formId}-out`" v-model="spending.output_price_usd_per_mtok" class="mm-input" type="number" min="0" max="1000000" step="any" inputmode="decimal" placeholder="Built-in price" :aria-invalid="!!fieldErrors.output_price_usd_per_mtok" :aria-describedby="fieldErrors.output_price_usd_per_mtok ? `${formId}-out-err` : undefined" /><small v-if="fieldErrors.output_price_usd_per_mtok" :id="`${formId}-out-err`" class="err">{{ fieldErrors.output_price_usd_per_mtok }}</small></div>
                  </div>
                  <p class="mm-conn-help">These are estimates and may differ from your invoice. They do not set a limit at your provider.</p>
                </div></details>
              </div>

              <div v-else-if="tab === 'memory'" class="settings-fields">
                <fieldset class="settings-choices"><legend class="ws-sr-only">Memory provider</legend>
                  <label v-for="item in state.memory.providers" :key="item.id" class="mm-conn-card settings-choice" :class="{ 'is-active': memory.backend === item.id, disabled: !item.supported }"><input v-model="memory.backend" type="radio" name="memory-backend" :value="item.id" :disabled="!item.supported" /><span><span class="mm-conn-title"><b>{{ item.label }}</b><span v-if="!item.supported" class="mm-badge idle">Not available</span><span v-else-if="item.id === state.memory.backend" class="mm-badge accent">In use</span></span><small>{{ item.description }}</small></span></label>
                </fieldset>
                <div v-if="memory.backend === 'cognee'" class="mm-field"><label :for="`${formId}-cognee`">Cognee service address</label><input :id="`${formId}-cognee`" v-model="memory.cognee_url" class="mm-input" type="url" placeholder="http://localhost:8000" /></div>
                <div v-if="memory.backend === 'zep'" class="mm-field"><label :for="`${formId}-zep`">Zep API key</label><input :id="`${formId}-zep`" v-model="memory.zep_api_key" class="mm-input" type="password" autocomplete="new-password" :placeholder="state.memory.zep_key_configured ? 'Saved. Leave blank to keep it' : 'Paste your Zep API key'" /></div>
                <div class="mm-conn-card settings-group settings-switches">
                  <div class="settings-switch"><span><label :for="`${formId}-embed`">Find related memories by meaning</label><small :id="`${formId}-embed-help`">Uses free local embeddings, not just matching words.</small></span><SwitchRoot :id="`${formId}-embed`" v-model="memory.embeddings" class="ss-switch" :aria-describedby="`${formId}-embed-help`"><SwitchThumb class="ss-thumb" /></SwitchRoot></div>
                  <div class="settings-switch"><span><label :for="`${formId}-learn`">Learn from what people did</label><small :id="`${formId}-learn-help`">Turns simulation activity into memory during new runs. Costs extra model calls.</small></span><SwitchRoot :id="`${formId}-learn`" v-model="memory.extract_activity" class="ss-switch" :aria-describedby="`${formId}-learn-help`"><SwitchThumb class="ss-thumb" /></SwitchRoot></div>
                </div>
              </div>

              <div v-else class="settings-fields">
                <div class="mm-conn-card settings-status-card"><ShieldCheck :size="18" aria-hidden="true" /><div><span class="mm-conn-title"><b>Jev</b><span class="mm-badge" :class="state.jev.configured ? 'ok' : 'idle'">{{ state.jev.configured ? 'Key saved' : 'Not set up' }}</span></span><p class="mm-conn-help">{{ state.jev.reason || 'Optional. Without it, simpler built-in scoring is used.' }}</p></div></div>
                <div class="mm-conn-card settings-group">
                  <div class="settings-grid"><label class="mm-field">Connect through<select v-model="jev.route" class="mm-input"><option value="typesafe">Typesafe (direct)</option><option value="openrouter">OpenRouter</option></select></label><label class="mm-field">Model<input v-model="jev.model" class="mm-input" placeholder="Default" /></label></div>
                  <div class="mm-field"><label :for="`${formId}-jev-key`">API key</label><input :id="`${formId}-jev-key`" v-model="jev.api_key" class="mm-input" type="password" autocomplete="new-password" :placeholder="state.jev.key_configured ? 'Saved. Leave blank to keep it' : 'Paste a key for the route above'" /><small v-if="jev.route === 'openrouter'">Shared with other OpenRouter features on this computer.</small></div>
                </div>
                <div class="mm-conn-card settings-group">
                  <div class="settings-grid"><label class="mm-field">Label reactions<select v-model="jev.labels" class="mm-input"><option value="auto">When a key is set</option><option value="on">Always</option><option value="off">Never</option></select></label><label class="mm-field">Score survey answers with<select v-model="jev.ssr_engine" class="mm-input"><option value="embeddings">Local embeddings (free)</option><option value="jev">Jev</option></select></label></div>
                </div>
                <details class="mm-advanced"><summary><ChevronRight aria-hidden="true" />Advanced: speed and retries</summary><div>
                  <div class="settings-grid settings-grid-three">
                    <div v-for="f in jevNumbers" :key="f.key" class="mm-field"><label :for="`${formId}-${f.key}`">{{ f.label }}</label><input :id="`${formId}-${f.key}`" v-model="jev[f.key]" class="mm-input" type="number" :min="f.min" :max="f.max" inputmode="numeric" :aria-invalid="!!fieldErrors[f.key]" :aria-describedby="fieldErrors[f.key] ? `${formId}-${f.key}-err` : undefined" /><small v-if="fieldErrors[f.key]" :id="`${formId}-${f.key}-err`" class="err">{{ fieldErrors[f.key] }}</small></div>
                  </div>
                </div></details>
              </div>
            </form>
          </TabsContent>
          <div v-if="state && !loading && formTabs.includes(tab)" class="settings-footer">
            <span v-if="error" class="settings-footer-error" role="alert"><CircleAlert :size="15" aria-hidden="true" />{{ error }}</span>
            <span v-else-if="saved" class="settings-saved" role="status"><Check :size="14" aria-hidden="true" />Saved</span>
            <span v-else-if="state.restart_required" class="settings-note" role="status">Restart MarketMirror to use the new memory settings.</span>
            <span v-else class="settings-note"><InfoHint :theme="theme" label="When changes apply">Changes apply to new chats and runs. Saving makes no model call.</InfoHint></span>
            <Button type="submit" :form="formId" :disabled="saving"><LoaderCircle v-if="saving" :size="15" class="settings-spin" aria-hidden="true" />{{ saving ? 'Saving…' : 'Save changes' }}</Button>
          </div>
        </div>
      </TabsRoot>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
/* One fixed height for every section, so the dialog does not jump when you switch; the section body scrolls. */
:global(.workspace-settings){width:min(960px,calc(100vw - 40px));max-width:960px!important;height:min(720px,92dvh);max-height:92dvh;overflow:hidden;border-radius:20px!important;padding:0!important;color:var(--text);background:var(--panel)!important;border-color:var(--line)!important;gap:0!important;display:flex!important;flex-direction:column}
.settings-header{flex-shrink:0;padding:22px 28px 18px;border-bottom:1px solid var(--line)}
:global(.workspace-settings [data-slot=dialog-title]){font-size:20px;font-weight:600;line-height:1.4;letter-spacing:-.4px}
:global(.workspace-settings [data-slot=dialog-description]){font-size:13px;line-height:1.6;color:var(--muted);margin-top:4px}
.settings-body{display:grid;grid-template-columns:200px minmax(0,1fr);flex:1;min-height:0;overflow:hidden}
/* Vertical section list: the chosen section is filled; focus gets its own ring outside the fill. */
.settings-tabs{display:flex;flex-direction:column;gap:2px;padding:16px 12px;border-right:1px solid var(--line);background:var(--panel-2);overflow-y:auto}
.settings-tab{display:flex;align-items:center;gap:10px;width:100%;min-height:40px;padding:0 12px;border:0;border-radius:8px;background:transparent;color:var(--muted);font-size:13px;font-weight:500;line-height:1.4;text-align:left;cursor:pointer}
.settings-tab:hover{background:color-mix(in srgb,var(--text) 5%,transparent);color:var(--text)}
.settings-tab[data-state='active']{background:var(--accent-2);color:var(--text);font-weight:600}
.settings-tab[data-state='active'] :deep(svg){color:var(--accent)}
.settings-tab:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.settings-tab-label{flex:1;min-width:0}
.settings-tab-select{display:none}
.settings-unsaved-dot{width:7px;height:7px;border-radius:50%;background:var(--accent);flex-shrink:0}
.settings-pane{display:flex;flex-direction:column;min-width:0;min-height:0;overflow:hidden}
.settings-main{flex:1;min-height:0;padding:24px 28px 28px;overflow-y:auto;overscroll-behavior:contain}
.settings-main:focus-visible{outline:2px solid var(--accent);outline-offset:-4px;border-radius:8px}
.settings-intro{margin-bottom:18px}
.settings-intro h3{margin:0 0 4px;font-size:18px;font-weight:600;letter-spacing:-.2px}
.settings-intro p,.settings-note{margin:0;font-size:13px;line-height:1.6;color:var(--muted)}
.settings-fields{display:grid;gap:14px}
.settings-group{display:grid;gap:14px}
.settings-help{display:flex;align-items:flex-start;justify-content:space-between;gap:14px;color:var(--muted);font-size:12px;line-height:1.65}
.settings-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;align-items:start}
.settings-grid-three{grid-template-columns:repeat(3,1fr)}
.settings-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}
.settings-stats>div{display:grid;gap:6px;align-content:start}
.settings-stats small{font-size:12px;color:var(--muted)}
.settings-stats strong{font-size:20px;font-weight:600;letter-spacing:-.3px}
.settings-stats strong span{font-size:13px;font-weight:400;color:var(--muted)}
.settings-stats .mm-badge{justify-self:start}
.settings-link{justify-self:start;border:0;background:transparent;padding:0;color:var(--accent);font-size:13px;text-decoration:underline;text-underline-offset:3px;cursor:pointer;min-height:24px}
.settings-conn-list{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.settings-conn-list li{display:flex;align-items:center;gap:10px;padding:10px 12px;border:1px solid var(--line);border-radius:12px;background:var(--panel)}
.settings-conn-list li>span:nth-child(2){flex:1;min-width:0;display:grid}
.settings-conn-list b{font-size:13px;font-weight:600;overflow-wrap:anywhere}
.settings-conn-list small{font-size:12px;color:var(--muted)}
.settings-conn-list .mm-conn-icon{width:30px;height:30px}
.settings-conn-cta{display:flex;align-items:center;justify-content:space-between;gap:16px}
.settings-conn-cta b{font-size:14px}
.settings-conn-cta>button{flex-shrink:0}
.settings-choices{display:grid;gap:8px;border:0;margin:0;padding:0}
.settings-choice{display:flex;gap:12px;align-items:flex-start;cursor:pointer;padding:12px 14px}
.settings-choice input{width:16px;height:16px;margin-top:2px;accent-color:var(--accent);flex-shrink:0}
.settings-choice>span{display:grid;gap:4px;min-width:0}
.settings-choice b{font-size:14px;font-weight:600}
.settings-choice small{font-size:12px;line-height:1.6;color:var(--muted)}
.settings-choice.disabled{opacity:.6;cursor:not-allowed}
.settings-choice:focus-within{outline:2px solid var(--accent);outline-offset:2px}
.settings-switches{gap:0;padding-top:4px;padding-bottom:4px}
.settings-switch{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:12px 0}
.settings-switch+.settings-switch{border-top:1px solid var(--line)}
.settings-switch>span{display:grid;gap:4px;min-width:0}
.settings-switch label{font-size:13px;font-weight:550;color:var(--text);cursor:pointer}
.settings-switch small{color:var(--muted);font-size:12px;font-weight:400;line-height:1.6}
/* Switch (reka-ui SwitchRoot), the same look as on the Connections page. */
.ss-switch{position:relative;display:inline-flex;flex-shrink:0;align-items:center;width:36px;height:20px;padding:2px;border:0;border-radius:999px;background:color-mix(in srgb,var(--muted) 42%,var(--line));cursor:pointer;transition:background-color .15s}
.ss-switch[data-state='checked']{background:var(--accent)}
.ss-switch:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.ss-switch[data-disabled]{opacity:.5;cursor:not-allowed}
.ss-thumb{display:block;width:16px;height:16px;border-radius:50%;background:#fff;box-shadow:0 1px 2px rgb(0 0 0 / 25%);transition:transform .15s}
.ss-thumb[data-state='checked']{transform:translateX(16px)}
:global(.workspace-settings[data-theme='dark'] .ss-thumb[data-state='checked']){background:var(--primary-foreground,#2c2940)}
.settings-status-card{display:flex;gap:12px;align-items:flex-start}
.settings-status-card>svg{color:var(--accent);flex-shrink:0;margin-top:2px}
/* The footer sits under the scrolling section, never on top of it. */
.settings-footer{flex-shrink:0;display:flex;align-items:center;justify-content:space-between;gap:20px;padding:14px 28px;border-top:1px solid var(--line);background:var(--panel)}
.settings-footer>span{min-width:0}
.settings-footer button{flex-shrink:0;min-height:40px;padding:0 18px}
.settings-saved{display:flex;align-items:center;gap:6px;color:var(--yes);font-size:13px}
.settings-footer-error{display:flex;align-items:flex-start;gap:6px;color:var(--no);font-size:13px;line-height:1.5;overflow-wrap:anywhere}
.settings-footer-error svg{flex-shrink:0;margin-top:2px}
.settings-alert{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;padding:10px 12px;border:1px solid color-mix(in srgb,var(--no) 35%,var(--line));border-radius:10px;background:color-mix(in srgb,var(--no) 7%,var(--panel));color:var(--text);font-size:13px;line-height:1.55}
.settings-alert>svg{color:var(--no);flex-shrink:0}
.settings-alert>span{flex:1;min-width:180px;overflow-wrap:anywhere}
.settings-spin{animation:settings-spin 1s linear infinite}
@keyframes settings-spin{to{transform:rotate(360deg)}}
@media(prefers-reduced-motion:reduce){.settings-spin{animation:none}.ss-switch,.ss-thumb{transition:none}}
.settings-hosted-source{display:grid;gap:14px}
.settings-start{justify-self:start}
.settings-account-line{display:flex;align-items:center;justify-content:space-between;gap:12px;font-size:12px;color:var(--muted);overflow-wrap:anywhere}
.settings-account-line a{color:var(--accent);text-decoration:underline;text-underline-offset:3px}
.settings-account-links{display:flex;gap:12px;flex-shrink:0}
.settings-source-options{display:flex;flex-wrap:wrap;gap:16px}
.settings-source-options label{display:flex;align-items:center;gap:8px;font-size:13px}
.settings-source-options input{width:16px;height:16px;accent-color:var(--accent)}
.settings-fields button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
@media(pointer:coarse){.settings-tab{min-height:44px}.settings-switch{min-height:52px}}
@media(max-width:760px){
  /* On a phone the dialog fills the screen less a small margin; the section picker becomes a select. */
  :global(.workspace-settings){width:calc(100vw - 16px)!important;height:calc(100dvh - 16px);max-height:calc(100dvh - 16px);border-radius:16px!important}
  .settings-header{padding:18px 48px 14px 16px}
  .settings-body{grid-template-columns:1fr;grid-template-rows:auto minmax(0,1fr)}
  .settings-tabs{display:none}
  .settings-tab-select{display:flex;align-items:center;position:relative;margin:12px 16px 0}
  .settings-tab-select select{width:100%;height:44px;padding:0 36px 0 14px;border:1px solid var(--line)!important;border-radius:10px;background:var(--panel-2)!important;color:var(--text);font-size:14px;font-weight:550;appearance:none}
  .settings-tab-select select:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
  .settings-tab-select svg{position:absolute;right:14px;transform:rotate(90deg);pointer-events:none;color:var(--muted)}
  .settings-main{padding:16px 16px 20px}
  .settings-grid,.settings-grid-three{grid-template-columns:1fr}
  .settings-conn-cta{flex-direction:column;align-items:stretch}
  .settings-footer{padding:12px 16px;gap:12px}
  .settings-footer .settings-note{font-size:12px}
}
@media(max-width:420px){.settings-footer{flex-direction:column;align-items:stretch}.settings-footer button{width:100%}}
</style>
