<template>
  <section class="artifact-explorer" aria-label="Saved reports">
    <div class="artifact-heading"><h3>Explore the complete research</h3><p>Choose a report to see its findings, charts, and recorded evidence.</p></div>
    <label class="artifact-search"><Search :size="15" /><input v-model="search" type="search" placeholder="Find audience, pricing, research, usage…" aria-label="Find a saved report" /></label>
    <TabsRoot v-if="!search && categories.length" :model-value="category" @update:model-value="chooseCategory">
      <TabsList class="artifact-categories" aria-label="Report categories"><TabsTrigger v-for="group in categories" :key="group" :value="group">{{ group }}</TabsTrigger></TabsList>
      <TabsContent v-for="group in categories" :key="group" :value="group" class="artifact-reports" :aria-label="`${group} reports`">
        <button v-for="report in reportsIn(group)" :key="report.file" type="button" :aria-pressed="selected === report.file" :title="report.title" @click="select(report.file)"><FileChartColumn :size="16" aria-hidden="true" /><span>{{ report.title }}</span></button>
      </TabsContent>
    </TabsRoot>
    <div v-else class="artifact-reports" role="group" aria-label="Matching reports"><button v-for="report in filtered" :key="report.file" type="button" :aria-pressed="selected === report.file" :title="report.title" @click="select(report.file)"><FileChartColumn :size="16" aria-hidden="true" /><span>{{ report.title }}</span></button><p v-if="!filtered.length" class="ws-note">No matching reports. Search the advanced source files below for technical records.</p></div>
    <article class="artifact-content" aria-live="polite">
      <header v-if="selected" class="artifact-toolbar"><h4 :title="selectedInfo.title">{{ selectedInfo.title }}</h4><p>Saved findings and recorded values from this experiment.</p></header>
      <div v-if="error" class="artifact-alert" role="alert"><CircleAlert :size="18" aria-hidden="true" /><div><strong>Couldn’t open {{ selectedInfo.title.toLowerCase() }}</strong><p>{{ error }}</p></div><Button variant="outline" size="sm" @click="select(selected)"><RefreshCw :size="14" aria-hidden="true" />Retry</Button></div>
      <LoadingSkeleton v-else-if="loading" :lines="5" :label="`Opening ${selectedInfo.title.toLowerCase()}`" />
      <template v-else-if="selected"><ResultTree v-if="/\.(json|csv)$/i.test(selected)" :key="selected" :value="content" :theme="theme" /><MarkdownText v-else-if="selected.endsWith('.md')" :text="String(content || '')" /><pre v-else-if="!selected.endsWith('.html')" class="artifact-text">{{ content }}</pre><div v-else class="artifact-html"><p class="ws-note">Open the original interactive dashboard in a separate tab.</p><Button variant="outline" size="sm" @click="openSaved">Open saved dashboard<ArrowUpRight :size="14" aria-hidden="true" /></Button></div></template>
      <p v-else class="ws-note">No reports were saved in this run.</p>
    </article>
    <details class="artifact-advanced"><summary>Advanced: source files & downloads</summary><p class="ws-note">All {{ files.length }} original files remain available. Select a source to inspect it or download the selected file.</p><div class="artifact-source-list"><button v-for="file in sourceFiles" :key="file" type="button" :aria-pressed="selected === file" @click="select(file)">{{ file }}</button></div><div v-if="selected" class="artifact-download"><code>{{ selected }}</code><Button variant="outline" size="sm" @click="save"><Download :size="14" aria-hidden="true" />Download original</Button></div></details>
  </section>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { TabsContent, TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import { FileChartColumn, Download, Search, ArrowUpRight, CircleAlert, RefreshCw } from 'lucide-vue-next'
import { Button } from '../ui/button'
import LoadingSkeleton from './LoadingSkeleton.vue'
import ResultTree from './ResultTree.vue'
import MarkdownText from './MarkdownText.vue'
import { parseCsv } from '../../workspace/parseCsv.js'
import { api, download, openHtml } from '../../workspace/api.js'
import { reportInfo, preferredReport } from '../../workspace/reportPresentation'
const props = defineProps({ name: { type: String, required: true }, files: { type: Array, default: () => [] }, theme: { default: 'light' } })
const search = ref(''), selected = ref(''), category = ref('Results'), content = ref(null), loading = ref(false), error = ref('')
let request = 0, currentName = ''
const reports = computed(() => props.files.map(reportInfo))
const categories = computed(() => [...new Set(reports.value.filter(report => report.category !== 'Advanced').map(report => report.category))])
const selectedInfo = computed(() => reportInfo(selected.value))
const filtered = computed(() => reports.value.filter(report => report.category !== 'Advanced' && (search.value ? `${report.title} ${report.file}`.toLowerCase().includes(search.value.toLowerCase()) : report.category === category.value)))
const sourceFiles = computed(() => props.files.filter(file => !search.value || `${file} ${reportInfo(file).title}`.toLowerCase().includes(search.value.toLowerCase())))
const reportsIn = group => reports.value.filter(report => report.category === group)
function chooseCategory(group) { category.value = group; const file = reports.value.find(report => report.category === group)?.file; if (file) select(file) }
watch(() => [props.name, props.files], () => { if (currentName !== props.name || !props.files.includes(selected.value)) { currentName = props.name; const file = preferredReport(props.files); category.value = reportInfo(file).category; if (file) select(file); else { request++; selected.value = ''; content.value = null } } }, { immediate: true })
async function select(file) {
 const ticket = ++request; selected.value = file; error.value = ''; content.value = null; loading.value = true
 try { const data = file.endsWith('.html') ? null : await api(`/api/runs/${encodeURIComponent(props.name)}/files/${encodeURIComponent(file)}`); if (ticket === request) content.value = file.endsWith('.csv') ? parseCsv(String(data)) : data }
 catch (err) { if (ticket === request) error.value = err.message }
 finally { if (ticket === request) loading.value = false }
}
async function save() { try { await download(props.name, selected.value) } catch (err) { error.value = err.message } }
async function openSaved() { try { await openHtml(props.name, selected.value) } catch (err) { error.value = err.message } }
</script>
<style scoped>
.artifact-explorer{margin-top:28px;padding-top:25px;border-top:1px solid var(--line)}.artifact-heading h3{font-size:17px;font-weight:550;margin-bottom:7px}.artifact-heading p,.artifact-toolbar p{font-size:12px;color:var(--muted);line-height:1.7}.artifact-search{display:flex;align-items:center;gap:9px;margin:18px 0;padding:0 12px;border:1px solid var(--line);border-radius:10px;color:var(--muted);background:var(--panel)}.artifact-search input{width:100%;padding:11px 0;border:0;background:none;color:var(--text);font:inherit;font-size:12px;outline:none}.artifact-search:focus-within{outline:2px solid var(--accent);outline-offset:2px}.artifact-categories{display:flex;flex-wrap:nowrap;gap:20px;margin-bottom:14px;border-bottom:1px solid var(--line);overflow-x:auto;scrollbar-width:none;overscroll-behavior-x:contain}.artifact-categories::-webkit-scrollbar{display:none}.artifact-categories button{position:relative;flex:0 0 auto;min-height:44px;padding:0;border:0;background:none;color:var(--muted);font:inherit;font-size:13px;font-weight:500;cursor:pointer;white-space:nowrap}.artifact-categories button:hover{color:var(--text)}.artifact-categories button[data-state=active]{color:var(--text);font-weight:600}.artifact-categories button[data-state=active]::after{content:'';position:absolute;left:0;right:0;bottom:-1px;height:2px;border-radius:2px;background:var(--accent)}.artifact-categories button:focus-visible{outline:2px solid var(--accent);outline-offset:-2px;border-radius:6px}.artifact-reports button:focus-visible,.artifact-source-list button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}.artifact-reports{display:flex;flex-wrap:wrap;gap:7px;margin-bottom:18px}.artifact-reports button{display:flex;align-items:center;gap:7px;max-width:100%;min-height:36px;padding:8px 11px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--muted);font-size:11px;text-align:left;cursor:pointer}.artifact-reports button[aria-pressed=true]{color:var(--text);border-color:var(--accent);background:var(--panel-2)}.artifact-content{min-width:0;padding:20px;border:1px solid var(--line);border-radius:14px;background:var(--panel)}.artifact-toolbar{margin-bottom:19px;padding-bottom:15px;border-bottom:1px solid var(--line)}.artifact-toolbar h4{font-size:15px;font-weight:550;margin:0 0 5px}.artifact-text{font-family:inherit;font-size:13px;line-height:1.8;white-space:pre-wrap;overflow-wrap:anywhere}.artifact-advanced{margin-top:17px;padding:14px 0;color:var(--muted);font-size:11px}.artifact-advanced>summary{cursor:pointer;font-size:12px}.artifact-advanced>.ws-note{margin:12px 0}.artifact-source-list{display:flex;flex-wrap:wrap;gap:6px}.artifact-source-list button{padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--muted);font:inherit;font-family:monospace;cursor:pointer}.artifact-source-list button[aria-pressed=true]{color:var(--text);border-color:var(--accent)}.artifact-download{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:15px}.artifact-download code{font-size:10px;overflow-wrap:anywhere}.ws-btn{display:inline-flex;align-items:center;gap:6px}@media(max-width:600px){.artifact-content{padding:15px}.artifact-download{align-items:flex-start;flex-direction:column}}
.artifact-reports[hidden]{display:none}.artifact-reports button>span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.artifact-reports button>svg{flex-shrink:0}.artifact-toolbar h4{overflow-wrap:anywhere}.artifact-html{display:flex;flex-direction:column;align-items:flex-start;gap:10px}.artifact-alert{display:flex;align-items:flex-start;gap:12px;padding:14px 16px;border:1px solid color-mix(in srgb,var(--no) 40%,var(--line));border-radius:12px;background:color-mix(in srgb,var(--no) 6%,var(--panel));color:var(--text)}.artifact-alert>svg{flex-shrink:0;margin-top:2px;color:var(--no)}.artifact-alert>div{flex:1;min-width:0}.artifact-alert strong{display:block;font-size:13px;font-weight:600}.artifact-alert p{margin-top:3px;font-size:12px;line-height:1.6;color:var(--muted);overflow-wrap:anywhere}@media(max-width:600px){.artifact-alert{flex-wrap:wrap}}
[data-slot='button'] { font-size: 13px; line-height: 1.4; }
[data-slot='button']:not([data-variant]), [data-slot='button'][data-variant='default'] { color: var(--accent-foreground, var(--panel)); }
[data-slot='button'][data-variant='link'] { color: var(--accent); }
[data-slot='button']:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
</style>
