<script setup>
// [browser-panel] Browser preview is not installed: the plain reason, an install button that asks first,
// live progress from the install job, then `ready` so the caller can retry the preview.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { Check, CircleAlert, Copy, Globe, LoaderCircle, RotateCcw, X } from 'lucide-vue-next'
import { api } from '../../../workspace/api.js'
import { INSTALL_DONE, afterInstall, browserClient, downloadText } from '../../../workspace/browserPanel.js'

const props = defineProps({
  compact: Boolean,          // the settings row: no heading, no retry wording
  autoRetry: { type: Boolean, default: true },
})
const emit = defineEmits(['ready', 'status'])
const client = browserClient(api)
const id = useId()
const status = ref(null), loading = ref(true), loadError = ref(''), confirming = ref(false), starting = ref(false)
const job = ref(null), startError = ref(''), copied = ref(false), finished = ref(false), cancelling = ref(false)
const confirmButton = ref(null), enableButton = ref(null), logBox = ref(null)
let timer = null, alive = true

const installing = computed(() => job.value && !INSTALL_DONE.has(job.value.state))
const allowed = computed(() => !!status.value?.install?.allowed)
const size = computed(() => downloadText(status.value?.download_mb))
const command = computed(() => status.value?.command || 'cd backend && uv sync --extra browser --inexact && uv run --no-sync python -m playwright install chromium')
const failed = computed(() => job.value && ['failed', 'cancelled'].includes(job.value.state))
const lines = computed(() => (job.value?.lines || []).slice(-60))

async function load(refresh = false) {
  loading.value = true; loadError.value = ''
  try {
    status.value = await client.status(refresh)
    emit('status', status.value)
    const last = status.value.install_job
    if (last && !INSTALL_DONE.has(last.state)) follow(last)
    else if (last && !status.value.ready && !job.value) job.value = last      // a recent failed install: say why
  } catch (error) {
    loadError.value = error.message || 'Browser preview status could not be read.'
  } finally { loading.value = false }
}

async function cancel() {
  if (!job.value?.job_id || cancelling.value) return
  cancelling.value = true; startError.value = ''
  try { follow(await client.cancel(job.value.job_id)) }
  catch (error) { startError.value = error.message || 'The install could not be cancelled.' }
  finally { cancelling.value = false }
}

async function start() {
  starting.value = true; startError.value = ''
  try {
    const data = await client.install()
    confirming.value = false
    if (data.ready) { await load(true); return done() }
    follow(data.progress || { job_id: data.job_id, state: 'queued', lines: [], progress: 0 })
  } catch (error) {
    startError.value = error.message || 'The install could not start.'
  } finally { starting.value = false }
}

function follow(progress) {
  job.value = progress
  clearTimeout(timer)
  if (INSTALL_DONE.has(progress.state)) return settle()
  timer = setTimeout(poll, 1000)
}

async function poll() {
  if (!alive || !job.value?.job_id) return
  try {
    const next = await client.progress(job.value.job_id)
    job.value = next
    const box = logBox.value
    const atEnd = box && box.scrollHeight - box.scrollTop - box.clientHeight < 24
    await nextTick()
    if (atEnd && logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight
    if (INSTALL_DONE.has(next.state)) return settle()
  } catch { /* a missed poll: try again */ }
  if (alive) timer = setTimeout(poll, 1000)
}

async function settle() {
  if (job.value?.state === 'succeeded') {
    status.value = { ...(status.value || {}), ...(job.value.status || {}), ready: true }
    emit('status', status.value)
    done()
  } else {
    await load(true)
  }
}

function done() {
  finished.value = true
  if (afterInstall(props.autoRetry) === 'retry') emit('ready')
}

async function askFirst() {
  confirming.value = true
  await nextTick(); confirmButton.value?.focus()
}
async function cancelAsk() {
  confirming.value = false
  await nextTick(); enableButton.value?.focus()
}
async function copy() {
  try { await navigator.clipboard.writeText(command.value); copied.value = true; setTimeout(() => { copied.value = false }, 2000) }
  catch { copied.value = false }
}

onMounted(() => load())
onBeforeUnmount(() => { alive = false; clearTimeout(timer) })
defineExpose({ reload: () => load(true) })
</script>

<template>
  <section class="bp-enable" :class="{ compact }" :aria-labelledby="compact ? undefined : `${id}-title`">
    <header v-if="!compact" class="bp-enable-head">
      <Globe :size="17" aria-hidden="true" />
      <h3 :id="`${id}-title`">{{ status?.ready || finished ? 'Browser preview is ready' : 'Browser preview is not set up' }}</h3>
    </header>

    <div v-if="loading && !status" class="bp-enable-line" role="status"><LoaderCircle class="bp-spin" :size="15" aria-hidden="true" />Checking browser preview…</div>
    <p v-else-if="loadError" class="bp-enable-error" role="alert"><CircleAlert :size="15" aria-hidden="true" />{{ loadError }} <button type="button" class="bp-link" @click="load()">Try again</button></p>

    <template v-else-if="status">
      <p v-if="compact && (status.ready || finished)" class="bp-enable-ok" role="status"><Check :size="15" aria-hidden="true" />Ready. Chat can preview public pages.</p>
      <p v-else-if="finished && autoRetry" class="bp-enable-ok" role="status"><Check :size="15" aria-hidden="true" />Installed. Opening the page again…</p>
      <div v-else-if="status.ready || finished" class="bp-actions">
        <p class="bp-enable-ok" role="status"><Check :size="15" aria-hidden="true" />{{ finished ? 'Installed. Open the page when you are ready.' : 'It is ready now.' }}</p>
        <button type="button" class="bp-btn" @click="emit('ready')"><RotateCcw :size="14" aria-hidden="true" />Try the page again</button>
      </div>
      <template v-else>
        <p class="bp-enable-reason">{{ status.reason }}</p>

        <div v-if="installing || failed" class="bp-progress">
          <div class="bp-progress-top">
            <span :id="`${id}-label`">{{ failed ? (job.state === 'cancelled' ? 'Install cancelled' : 'Install failed') : `Step ${Math.max(1, job.step || 1)} of ${job.steps || 2}: ${job.label}` }}</span>
            <span v-if="!failed">{{ job.progress || 0 }}%</span>
          </div>
          <div v-if="!failed" class="bp-bar" role="progressbar" :aria-labelledby="`${id}-label`" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="job.progress || 0"><span :style="{ width: `${job.progress || 0}%` }" /></div>
          <p v-if="failed && job.error" class="bp-enable-error" role="alert"><CircleAlert :size="15" aria-hidden="true" />{{ job.error }}</p>
          <pre v-if="lines.length" ref="logBox" class="bp-log" tabindex="0" aria-label="Install output">{{ lines.join('\n') }}</pre>
          <p class="bp-sr" aria-live="polite">{{ failed ? (job.state === 'cancelled' ? 'Install cancelled.' : 'Install failed.') : job.label }}</p>
          <div v-if="installing && allowed" class="bp-actions bp-cancel">
            <button type="button" class="bp-btn" :disabled="cancelling" @click="cancel"><LoaderCircle v-if="cancelling" class="bp-spin" :size="14" aria-hidden="true" /><X v-else :size="14" aria-hidden="true" />{{ cancelling ? 'Cancelling…' : 'Cancel install' }}</button>
          </div>
        </div>

        <template v-if="allowed && !installing">
          <div v-if="confirming" class="bp-confirm" role="group" :aria-label="`Download ${size}`">
            <p>This downloads {{ size }} onto the computer that runs MarketMirror: {{ status.download_mb > 100 ? 'the Playwright add-on and the Chromium browser' : 'the Playwright add-on' }}. It can take a few minutes. Continue?</p>
            <div class="bp-actions">
              <button ref="confirmButton" type="button" class="bp-btn primary" :disabled="starting" @click="start"><LoaderCircle v-if="starting" class="bp-spin" :size="14" aria-hidden="true" />Download and install</button>
              <button type="button" class="bp-btn" :disabled="starting" @click="cancelAsk">Cancel</button>
            </div>
          </div>
          <div v-else class="bp-actions">
            <button ref="enableButton" type="button" class="bp-btn primary" @click="askFirst"><RotateCcw v-if="failed" :size="14" aria-hidden="true" /><Globe v-else :size="14" aria-hidden="true" />{{ failed ? 'Try the install again' : 'Enable browser preview' }}</button>
            <span class="bp-hint">Downloads {{ size }}</span>
          </div>
          <p v-if="startError" class="bp-enable-error" role="alert"><CircleAlert :size="15" aria-hidden="true" />{{ startError }}</p>
        </template>
        <p v-else-if="!allowed" class="bp-enable-note">{{ status.install?.reason || 'Installing is not available here.' }}</p>

        <details class="bp-diy" :open="!allowed">
          <summary>Do it yourself</summary>
          <p>Run this on the computer that runs MarketMirror, then restart it:</p>
          <div class="bp-command"><code>{{ command }}</code><button type="button" class="bp-icon" :aria-label="copied ? 'Command copied' : 'Copy command'" :title="copied ? 'Copied' : 'Copy command'" @click="copy"><Check v-if="copied" :size="14" /><Copy v-else :size="14" /></button></div>
        </details>
      </template>
    </template>
  </section>
</template>

<style>
.bp-enable{border:1px solid var(--line);border-radius:14px;background:var(--panel);padding:14px 16px;margin:10px 0;color:var(--text);font-size:13px;line-height:1.6;min-width:0}
.bp-enable.compact{border:0;padding:0;margin:0;background:transparent}
.bp-enable-head{display:flex;align-items:center;gap:9px;margin-bottom:6px}.bp-enable-head h3{font-size:14px;font-weight:550;margin:0}.bp-enable-head svg{color:var(--muted);flex-shrink:0}
.bp-enable-reason{margin:0 0 10px;color:var(--text)}
.bp-enable-line,.bp-enable-ok,.bp-enable-error{display:flex;align-items:flex-start;gap:8px;margin:0 0 8px}.bp-enable-line{color:var(--muted)}.bp-enable-ok svg{color:var(--accent);margin-top:3px;flex-shrink:0}.bp-enable-error svg{color:var(--no,#b42318);margin-top:3px;flex-shrink:0}
.bp-enable-note{margin:0 0 8px;color:var(--muted)}
.bp-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.bp-enable .bp-btn{display:inline-flex;align-items:center;gap:7px;min-height:34px;padding:7px 13px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--text);font:inherit;font-size:12px;font-weight:500;cursor:pointer}
.bp-enable .bp-btn:hover{background:var(--panel-2)}.bp-enable .bp-btn:disabled{opacity:.6;cursor:wait}
.bp-enable .bp-btn.primary{background:var(--text);border-color:var(--text);color:var(--panel)}.bp-enable .bp-btn.primary:hover{opacity:.9;background:var(--text)}
.bp-hint{font-size:11px;color:var(--muted)}
.bp-confirm{border:1px solid var(--line);background:var(--panel-2);border-radius:10px;padding:11px 12px;margin-bottom:8px}.bp-confirm p{margin:0 0 10px}
.bp-progress{margin:4px 0 12px}.bp-cancel{margin-top:10px}.bp-progress-top{display:flex;justify-content:space-between;gap:10px;font-size:12px;margin-bottom:6px}
.bp-bar{height:6px;border-radius:6px;background:var(--panel-2);border:1px solid var(--line);overflow:hidden}.bp-bar span{display:block;height:100%;background:var(--accent);transition:width .4s ease}
.bp-log{max-height:150px;overflow:auto;margin:8px 0 0;padding:8px 10px;border-radius:8px;background:var(--panel-2);border:1px solid var(--line);font:11px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--muted)}
.bp-diy{margin-top:12px;font-size:12px;color:var(--muted)}.bp-diy summary{cursor:pointer;color:var(--text);font-weight:500}.bp-diy p{margin:8px 0 6px}
.bp-command{display:flex;align-items:flex-start;gap:6px;padding:8px 8px 8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--panel-2)}.bp-command code{flex:1;min-width:0;font:11px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--text);overflow-wrap:anywhere}
.bp-enable .bp-icon{display:grid;place-items:center;width:28px;height:28px;flex-shrink:0;border:0;border-radius:7px;background:transparent;color:var(--muted);cursor:pointer}.bp-enable .bp-icon:hover{background:var(--panel);color:var(--text)}
.bp-enable .bp-link{border:0;background:none;padding:0;color:var(--text);text-decoration:underline;font:inherit;cursor:pointer}
.bp-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.bp-enable :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.bp-spin{animation:bp-spin 1s linear infinite}@keyframes bp-spin{to{transform:rotate(360deg)}}
@media(prefers-reduced-motion:reduce){.bp-spin{animation:none}.bp-bar span{transition:none}}
</style>
