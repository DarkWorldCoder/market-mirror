<template>
  <Dialog :open="open" @update:open="$emit('update:open',$event)">
    <DialogContent class="ws-overlay connections-dialog sm:max-w-2xl" :data-theme="theme">
      <DialogHeader class="connections-header"><DialogTitle>Connect your tools</DialogTitle><DialogDescription>Bring your data and models into the conversation.</DialogDescription></DialogHeader>
      <TabsRoot v-model="tab" activation-mode="automatic" class="connections-tabs-root">
      <TabsList class="connection-tabs" aria-label="Connection category"><TabsTrigger value="data" class="cc-tab"><Database aria-hidden="true" />Data sources</TabsTrigger><TabsTrigger value="models" class="cc-tab"><Bot aria-hidden="true" />Model providers</TabsTrigger><TabsTrigger value="mcp" class="cc-tab"><Plug aria-hidden="true" />MCP servers</TabsTrigger></TabsList>
      <!-- One TabsContent per tab, written out: a ref inside v-for would be an array, and Connect MCP needs the one McpServers. -->
      <TabsContent value="data" class="connections-body">
      <div class="connection-list">
        <label class="connection-search"><Search :size="16" /><input v-model="search" type="search" placeholder="Find analytics, ads or documents" aria-label="Search data sources" /></label>
        <div class="connection-row"><span class="connection-icon"><FolderOpen /></span><div><b>Saved experiments</b><p>{{ runs.length }} saved runs with reports, responses and persona activity.</p></div><Button variant="outline" size="sm" @click="$emit('choose-run');$emit('update:open',false)">Choose run</Button></div>
        <div v-for="c in filteredSources" :key="c.name" class="connection-row"><span class="connection-icon" :style="{color:c.color,background:c.tint}"><BrandIcon v-if="c.brand" :brand="c.brand" :size="20" /><component v-else :is="c.icon" /></span><div><b>{{ c.name }}</b><p>{{ c.description }}</p><small class="connection-export">{{ c.export }}</small></div><Button v-if="c.name === 'Meta Ads' || c.name === 'Google Analytics'" variant="ghost" size="sm" @click="preset(c.name)">Connect MCP</Button><Button variant="outline" size="sm" @click="attach">Upload an export</Button></div>
        <p v-if="!filteredSources.length" class="connection-note">No matching sources. Try analytics, ads or documents.</p>
        <p class="connection-note">Add CSV, JSON or text exports as conversation context. Choose several files to compare sources together.</p>
      </div>
      </TabsContent>
      <TabsContent value="models" class="connections-body">
      <div v-if="error" class="connection-error" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>{{ error }}</span><Button variant="outline" size="sm" @click="load">Try again</Button></div><p v-if="notice" class="connection-notice" role="status">{{ notice }}</p>
      <div class="connection-list provider-list">
        <label class="connection-search"><Search :size="16" /><input v-model="modelSearch" type="search" placeholder="Find a provider or your own model" aria-label="Search model providers" /></label>
        <p v-if="loading" class="connection-note" role="status">Checking model configuration…</p>
        <template v-if="connectedLogins.length"><h3 class="provider-group">Connected on this server</h3><div v-for="login in connectedLogins" :key="login.id" class="connection-row provider-row"><span class="connection-icon"><BrandIcon v-if="brandFor(login.id)" :brand="brandFor(login.id)" :size="20" /><span v-else class="provider-initial">{{ login.label.slice(0, 1) }}</span></span><div><b>{{ login.label }}</b><p>Gateway running · available in the chat model selector</p></div><span class="provider-connected">Connected</span></div></template>
        <template v-if="cloudProviders.length"><h3 class="provider-group">Cloud API · bring your own key</h3>
        <p class="provider-caption">Your provider account, model and API key. Choose an available model identifier in settings.</p>
        <div v-for="p in cloudProviders" :key="p.id" class="connection-row provider-row"><span class="connection-icon"><BrandIcon v-if="brandFor(p.id)" :brand="brandFor(p.id)" :size="20" /><span v-else class="provider-initial">{{ p.label.slice(0, 1) }}</span></span><div><b>{{ p.label }}</b><p>{{ hasKey(p) ? 'API credentials saved' : 'Add your API key and model' }}</p></div><Button variant="outline" size="sm" @click="configureModel(p.id)">{{ hasKey(p) ? 'Edit' : 'Set up' }}</Button></div>
        </template>
        <template v-if="selfHostedProviders.length"><h3 class="provider-group">Self-hosted & custom models</h3>
        <p class="provider-caption">Connect Ollama, vLLM, LM Studio or another OpenAI-compatible server using its URL and model identifier.</p>
        <div v-for="p in selfHostedProviders" :key="p.id" class="connection-row provider-row"><span class="connection-icon"><BrandIcon v-if="brandFor(p.id)" :brand="brandFor(p.id)" :size="20" /><span v-else class="provider-initial">{{ p.id === 'compatible' ? 'AI' : p.label.slice(0,1) }}</span></span><div><b>{{ p.id === 'compatible' ? 'Your own model / API endpoint' : p.label }}</b><p>{{ p.id === 'compatible' ? 'Custom server URL, model name and optional token' : 'Use a model installed on your Ollama server' }}</p></div><Button variant="outline" size="sm" @click="configureModel(p.id)">Configure</Button></div>
        </template>
        <details v-if="availableLogins.length" class="api-connections"><summary>Existing server logins</summary><p class="connection-note">These CLIs run on the MarketMirror server. Your browser’s personal subscriptions are not automatically connected.</p><div v-for="login in availableLogins" :key="login.id" class="connection-row provider-row"><span class="connection-icon"><BrandIcon v-if="brandFor(login.id)" :brand="brandFor(login.id)" :size="20" /><span v-else class="provider-initial">{{ login.label.slice(0,1) }}</span></span><div><b>{{ login.label }}</b><p>{{ login.installed ? 'Installed on this server · uses its existing login' : 'Not installed on this server' }}</p></div><Button variant="outline" size="sm" :disabled="!login.installed || !!connecting" @click="connectLogin(login)">{{ connecting === login.id ? 'Connecting…' : 'Connect' }}</Button></div></details>
        <p v-if="!loading && !cloudProviders.length && !selfHostedProviders.length && !connectedLogins.length && !availableLogins.length" class="connection-note">{{ modelSearch.trim() ? 'No providers match your search.' : error ? 'The provider list could not be loaded.' : 'No model providers are configured.' }}</p>
      </div>
      </TabsContent>
      <TabsContent value="mcp" class="connections-body">
      <div class="connection-list">
        <McpServers ref="mcpList" :theme="theme" heading="MCP servers" @changed="emit('connected')" />
        <p class="connection-note">The full list, data imports and setup for other AI apps are on the <RouterLink to="/workspace/connectors" class="mcp-docs" @click="emit('update:open', false)">Connections page</RouterLink>.</p>
      </div>
      </TabsContent>
      </TabsRoot>
      <DialogFooter class="connections-footer"><Button variant="ghost" @click="configureModel('')"><Settings2 />Model settings</Button><Button variant="ghost" as-child><RouterLink to="/workspace/connectors" @click="emit('update:open', false)"><Plug />All connections</RouterLink></Button><Button @click="$emit('update:open',false)">Done</Button></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import { Bot, CircleAlert, Database, FileText, FolderOpen, ChartNoAxesCombined, ContactRound, Plug, Settings2, Search, MousePointerClick, Megaphone } from 'lucide-vue-next'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '../ui/dialog'
import BrandIcon from '../BrandIcon.vue'
import McpServers from './McpServers.vue'
import { RouterLink } from 'vue-router'
import './modal-controls.css'
import { api } from '../../workspace/api.js'
const props = defineProps({open:Boolean,theme:{type:String,default:'light'},runs:{type:Array,default:()=>[]},initialTab:{type:String,default:'data'}})
const emit = defineEmits(['update:open','attach','choose-run','connected','configure-model'])
function brandFor(id){return ({claude:'anthropic',anthropic:'anthropic',gemini:'googlegemini',ollama:'ollama'})[id] || ''}
const mcpList=ref(null)
// Connect MCP: switch to the MCP tab, then open the add dialog once McpServers has mounted there.
// The tab content mounts a little later than the next tick, so wait for the ref instead of counting ticks.
const pendingPreset=ref(null)
function preset(name){pendingPreset.value=name==='Custom MCP'?'':name;tab.value='mcp'}
watch([mcpList,pendingPreset],([list,name])=>{if(list&&name!==null){pendingPreset.value=null;list.openAdd(name)}},{flush:'post'})
const modelSearch=ref('')
function matchesModel(item){return `${item.label} ${item.id}`.toLowerCase().includes(modelSearch.value.trim().toLowerCase())}
const cloudProviders=computed(()=>(state.value.api_providers||[]).filter(p=>!['ollama','compatible'].includes(p.id)&&matchesModel(p)))
const selfHostedProviders=computed(()=>(state.value.api_providers||[]).filter(p=>['ollama','compatible'].includes(p.id)&&matchesModel(p)))
const connectedLogins=computed(()=>(state.value.logins||[]).filter(p=>isConnected(p.id)&&matchesModel(p)))
const availableLogins=computed(()=>(state.value.logins||[]).filter(p=>!isConnected(p.id)&&matchesModel(p)))
function configureModel(id){emit('update:open',false);emit('configure-model',({anthropic:'claude',compatible:'custom'})[id]||id)}
const search=ref('')
const tab=ref('data'),state=ref({}),loading=ref(false),error=ref(''),notice=ref(''),connecting=ref('')
const sources=[
 {name:'Google Analytics',brand:'googleanalytics',icon:ChartNoAxesCombined,color:'#b96a0b',tint:'#fff5e6',description:'Explore traffic, acquisition and conversion data from GA4 exports.',export:'GA4 → Reports → Download CSV.'},
 {name:'Google Ads',brand:'googleads',icon:MousePointerClick,color:'#4774ba',tint:'#edf3ff',description:'Compare campaign spend, clicks, conversions and search terms.',export:'Google Ads → Reports → Download .csv.'},
 {name:'Meta Ads',brand:'meta',icon:Megaphone,color:'#5966bf',tint:'#f0f0ff',description:'Review ad creative, audiences, performance and delivery exports.',export:'Ads Manager → Reports → Export .csv.'},
 {name:'PostHog and product analytics',brand:'posthog',icon:Database,color:'#ab6140',tint:'#fff1e9',description:'Understand product events, funnels and retention from your exports.',export:'PostHog → Data → Export CSV or JSON.'},
 {name:'Product documents',icon:FileText,color:'#6c62a1',tint:'#f4f0ff',description:'Add a product brief, research notes or a text document.',export:'Markdown or plain text.'},
 {name:'Customer feedback',icon:ContactRound,color:'#3d816a',tint:'#eaf7f0',description:'Ground your decisions in reviews, survey exports and interview notes.',export:'CSV, JSON or text export from your survey tool.'}
]
const filteredSources=computed(()=>sources.filter(c=>`${c.name} ${c.description}`.toLowerCase().includes(search.value.trim().toLowerCase())))
// A failed fetch says "Failed to fetch"; say what happened in plain words instead.
function plainError(e){const message=String(e?.message||'');return !message||/failed to fetch|networkerror|load failed|network request failed/i.test(message)?'Could not reach MarketMirror to list the model providers. Check that it is running, then try again.':message}
async function load(){loading.value=true;error.value='';try{state.value=await api('/api/setup/state')}catch(e){error.value=plainError(e)}finally{loading.value=false}}
watch(()=>props.open,open=>{if(open){pendingPreset.value=null;search.value='';modelSearch.value='';notice.value='';tab.value=['data','models','mcp'].includes(props.initialTab)?props.initialTab:'data';load()}},{immediate:true})
function isConnected(id){return(state.value.gateways||[]).some(g=>g.backend===id&&g.available!==false)}
function hasKey(p){return [p.key_env,...(p.alt_key_envs||[])].some(key=>key&&state.value.keys?.[key])}
function attach(){emit('update:open',false);emit('attach')}
async function connectLogin(login){await connect({kind:'login',backend:login.id,port:login.port,model:login.default_model},login.id)}
async function connect(body,id){connecting.value=id;error.value='';notice.value='';try{await api('/api/setup/provider',{method:'POST',body});notice.value='Connection updated. Your model selector has been refreshed.';await load();emit('connected');window.dispatchEvent(new Event('mm-provider-changed'))}catch(e){error.value=e.message}finally{connecting.value=''}}
</script>
<style scoped>
:global(.connections-dialog){width:min(760px,calc(100vw - 32px));max-width:760px!important;max-height:min(850px,90dvh);overflow:hidden;gap:18px;display:flex!important;flex-direction:column;padding:24px!important}.connections-header,.connections-footer,.connection-tabs{flex-shrink:0}.connections-body{flex:1;min-height:0;overflow:auto;overscroll-behavior:contain;padding:0 5px 4px 0}.connections-footer{padding-top:14px;border-top:1px solid var(--line)}.connection-tabs{display:flex;flex-wrap:wrap;gap:6px;padding:4px;border-radius:10px;background:var(--panel-2);width:fit-content}.connection-list{display:flex;flex-direction:column;gap:0}.connection-row{display:flex;gap:14px;align-items:center;padding:18px 0;border-bottom:1px solid var(--line)}.connection-row>div{min-width:0;flex:1}.connection-row b{font-size:13px;font-weight:550}.connection-row p{font-size:12px;line-height:1.7;color:var(--muted);margin-top:5px}.connection-icon{width:36px;height:36px;background:var(--panel-2);border-radius:9px;display:grid;place-items:center;flex-shrink:0}.connection-icon svg{width:18px;height:18px;color:inherit}.connection-method{font-size:10px;color:var(--muted);border:1px solid var(--line);border-radius:5px;padding:2px 5px;margin-left:8px;white-space:nowrap}.connection-note{font-size:12px;line-height:1.8;color:var(--muted);margin-top:16px}.connection-error,.connection-notice{font-size:13px;padding:12px;background:var(--panel-2);border-radius:8px;line-height:1.7}.connection-error{color:var(--no)}.connection-retry{margin-left:8px;padding:2px 8px;border:1px solid currentColor;border-radius:6px;background:transparent;color:inherit;font:inherit;cursor:pointer}.api-connections{margin-top:16px}.api-connections summary{cursor:pointer;font-size:13px;font-weight:500}@media(max-width:500px){.connection-row{gap:10px;flex-wrap:wrap}.connection-row>div{min-width:180px}.connection-row>button,.connection-row>a{margin-left:46px}.connection-method{display:none}}
.connection-search{display:flex;align-items:center;gap:9px;min-height:42px;margin-bottom:6px;padding:0 12px;border:1px solid var(--line);border-radius:9px;color:var(--muted)}.connection-search input{width:100%;min-width:0;background:transparent;border:0;outline:none;font:inherit;font-size:13px;color:var(--text)}.connection-search:focus-within{outline:2px solid var(--accent);outline-offset:2px}:global(.connections-dialog[data-theme='dark'] .connection-icon){background:var(--panel-2)!important;color:var(--text)!important}
.mcp-presets{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0}.mcp-form{display:grid;gap:16px;padding:20px;border:1px solid var(--line);border-radius:14px;margin:4px 0 18px}.mcp-form-title{display:flex;justify-content:space-between;gap:12px;font-size:14px}.mcp-form-title button,.mcp-controls button{border:0;background:transparent;color:var(--muted);font:inherit;font-size:12px;cursor:pointer}.mcp-form label{display:grid;gap:8px;font-size:12px}.mcp-form input,.mcp-form select{width:100%;height:42px;padding:0 12px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--text);font:inherit;font-size:13px}.mcp-form>.connection-note{margin:0}.mcp-form>button{justify-self:start;cursor:pointer}.mcp-docs{color:var(--accent);font-size:12px;text-decoration:underline;text-underline-offset:3px}.mcp-controls{display:flex;align-items:center;gap:16px;padding:14px 0}.mcp-controls label{display:flex;gap:9px;align-items:center;flex:1;font-size:12px}.mcp-tools{margin:16px 0}.mcp-tools summary{font-size:12px;cursor:pointer}.mcp-tools>label{display:flex;gap:10px;padding:14px 0;border-bottom:1px solid var(--line)}.mcp-tools input{margin-top:3px;flex-shrink:0}.mcp-tools span{display:grid;gap:6px;min-width:0}.mcp-tools b{font-size:12px;overflow-wrap:anywhere}.mcp-tools small{font-size:12px;line-height:1.7;color:var(--muted);overflow-wrap:anywhere}.mcp-server{border-top:1px solid var(--line);margin-top:14px}.mcp-endpoint{font-size:11px!important;overflow-wrap:anywhere}.mcp-controls input,.mcp-tools input{accent-color:var(--accent)}.mcp-form input:focus-visible,.mcp-form select:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.provider-group{margin:24px 0 8px;font-size:12px;font-weight:600;color:var(--text)}.provider-caption{margin:0 0 8px;font-size:12px;line-height:1.7;color:var(--muted)}.provider-row{padding:12px 0;gap:12px}.provider-row b{font-size:13px}.provider-row p{font-size:12px;margin-top:4px}.provider-row .connection-icon{width:34px;height:34px}.provider-initial{font-size:13px;font-weight:600;color:var(--text)}.provider-connected{font-size:12px;color:var(--muted)}
</style>

<style scoped>
:global(.connections-dialog [data-slot=dialog-title]){font-size:20px;font-weight:600;line-height:1.4;letter-spacing:-.4px}
:global(.connections-dialog [data-slot=dialog-description]){font-size:12px;line-height:1.7;color:var(--muted);margin-top:6px}
/* Top-level tabs: the same segmented control as the Connections page. */
.connections-tabs-root{display:flex;flex-direction:column;gap:18px;flex:1;min-height:0}
.connection-tabs{display:inline-flex;align-items:center;gap:4px;max-width:100%;padding:4px;border:1px solid var(--line);border-radius:12px;background:var(--panel-2);overflow-x:auto;scrollbar-width:none}
.connection-tabs::-webkit-scrollbar{display:none}
.cc-tab{display:inline-flex;flex-shrink:0;align-items:center;gap:8px;min-height:36px;padding:0 14px;border:1px solid transparent;border-radius:8px;background:transparent;color:var(--muted);font-size:13px;font-weight:500;line-height:1.4;white-space:nowrap;cursor:pointer}
.cc-tab svg{width:16px;height:16px;flex-shrink:0}
.cc-tab:hover{color:var(--text)}
.cc-tab[data-state='active']{border-color:var(--line);background:var(--panel);color:var(--text);font-weight:600;box-shadow:0 1px 3px rgb(30 30 60 / 8%)}
.cc-tab:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.connections-body:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}
.connection-error{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;border:1px solid color-mix(in srgb,var(--no) 35%,var(--line));background:color-mix(in srgb,var(--no) 7%,var(--panel))!important;color:var(--text)!important}
.connection-error>svg{color:var(--no);flex-shrink:0}
.connection-error>span{flex:1;min-width:180px}
@media(max-width:560px){.connection-tabs{display:flex;width:100%}.cc-tab{flex:1 0 auto;justify-content:center;padding:0 10px}}
@media(pointer:coarse){.cc-tab{min-height:44px}}
</style>
