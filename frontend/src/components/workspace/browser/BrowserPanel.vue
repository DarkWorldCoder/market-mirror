<script setup>
// [browser-panel] A docked, read-only browser pane next to the chat. Every page is a server snapshot (an image);
// typing a URL, a link, reload or a viewport change takes a new one. Back and forward walk this chat's snapshots.
// Under 1024 px it becomes a full-height sheet over the chat.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { ArrowLeft, ArrowRight, CircleAlert, ExternalLink, Globe, Image as ImageIcon, Link2, LoaderCircle, Monitor, PanelRightOpen, RotateCw, Smartphone, Tablet, X } from 'lucide-vue-next'
import { api, authHeaders, ensureSession } from '../../../workspace/api.js'
import {
  NARROW_BREAKPOINT, VIEWPORTS, back, browserClient, canBack, canForward, clampWidth, current, displayUrl,
  emptyHistory, entryFromObservation, forward, historyFrom, isBrowserMissing, keyWidth, loadWidth, newCaptures,
  normalizeUrl, push, replace, safeImagePath, saveWidth, viewportOf, widthBounds,
} from '../../../workspace/browserPanel.js'
import BrowserEnableCard from './BrowserEnableCard.vue'

const props = defineProps({
  chatId: { type: String, default: '' },
  captures: { type: Array, default: () => [] },
  theme: { type: String, default: 'light' },
})
const histories = new Map()        // chat id -> history, for this page's lifetime
const client = browserClient(api)
const id = useId()
const icons = { desktop: Monitor, tablet: Tablet, phone: Smartphone }

const dock = ref(null), panelEl = ref(null), urlField = ref(null)
const open = ref(false), narrow = ref(false), viewportWidth = ref(typeof window === 'undefined' ? 1440 : window.innerWidth)
const width = ref(loadWidth(storage(), viewportWidth.value))
const history = ref(emptyHistory())
const viewport = ref('desktop')
const address = ref(''), addressError = ref(''), editing = ref(false)
const loading = ref(false), pending = ref(null), error = ref(''), missing = ref(false)
const image = ref(''), imageLoading = ref(false), imageError = ref(''), frameIndex = ref(0)
const showLinks = ref(false), announce = ref(''), dragging = ref(false)
let controller = null, imageVersion = 0, opener = null, media = null

const entry = computed(() => current(history.value))
const frames = computed(() => entry.value?.frames || [])
const frame = computed(() => frames.value[frameIndex.value] || frames.value[0] || null)
const bounds = computed(() => widthBounds(viewportWidth.value))
const naturalWidth = computed(() => viewportOf(entry.value?.viewport || viewport.value).width)
const external = computed(() => entry.value?.url || '')
const hasHistory = computed(() => history.value.entries.length > 0)

function storage() { try { return window.localStorage } catch { return null } }

// ------------------------------------------------------------------------------------------------ chat sync

watch(() => props.chatId, (chat, before) => {
  if (before !== undefined) histories.set(before || '', history.value)
  history.value = histories.get(chat || '') || historyFrom(props.captures.map(item => entryFromObservation(item)))
  cancelPending()
  error.value = ''; missing.value = false; showLinks.value = false
  if (open.value && !hasHistory.value) close(false)
}, { immediate: true })

watch(() => props.captures.map(item => item?.session_id).join(','), () => {
  const fresh = newCaptures(history.value, props.captures)
  if (!fresh.length) return
  let next = history.value
  for (const item of fresh) next = push(next, entryFromObservation(item))
  history.value = next
  error.value = ''; missing.value = false
  openPanel({ focus: narrow.value })
})

watch(entry, value => {
  frameIndex.value = 0
  showLinks.value = false
  if (!editing.value) address.value = value?.url || address.value
  if (value) viewport.value = value.viewport
  nextTick(() => { if (urlField.value && document.activeElement !== urlField.value) urlField.value.scrollLeft = 0 })
}, { immediate: true })

// ------------------------------------------------------------------------------------------------ open / close

async function openPanel({ focus = true } = {}) {
  if (!open.value) opener = document.activeElement
  open.value = true
  await nextTick()
  if (focus || narrow.value) (hasHistory.value ? panelEl.value : urlField.value)?.focus()
}

function close(restore = true) {
  open.value = false
  cancelPending()
  if (restore && opener && document.contains(opener)) opener.focus()
  opener = null
}

function show(observation) {
  const item = entryFromObservation(observation)
  if (!item) return
  const at = history.value.entries.findIndex(e => e.id === item.id)
  history.value = at >= 0 ? { ...history.value, index: at } : push(history.value, item)
  error.value = ''; missing.value = false
  openPanel()
}

defineExpose({ show, open: openPanel, close })

// ------------------------------------------------------------------------------------------------ snapshots

function cancelPending() { controller?.abort(); controller = null; loading.value = false; pending.value = null }

async function navigate(url, { replaceCurrent = false, view = viewport.value } = {}) {
  cancelPending()
  controller = new AbortController()
  const own = controller
  pending.value = { url, viewport: view, replaceCurrent }
  loading.value = true; error.value = ''; missing.value = false; showLinks.value = false
  announce.value = `Taking a snapshot of ${displayUrl(url)}`
  try {
    const observation = await client.observe(url, view, own.signal)
    if (own !== controller) return
    const item = entryFromObservation({ ...observation, viewport: view }, view)
    history.value = replaceCurrent ? replace(history.value, item) : push(history.value, item)
    announce.value = `Loaded ${item.title || displayUrl(item.url)}`
  } catch (err) {
    if (own !== controller || err.name === 'AbortError') return
    missing.value = isBrowserMissing(err.message)
    error.value = missing.value ? '' : (err.message || 'The page could not be captured.')
    announce.value = missing.value ? 'Browser preview is not set up' : `Could not capture the page: ${error.value}`
  } finally {
    if (own === controller) { loading.value = false; controller = null }
  }
}

function submitAddress() {
  addressError.value = ''
  let url
  try { url = normalizeUrl(address.value) } catch (err) { addressError.value = err.message; return }
  editing.value = false
  address.value = url
  navigate(url)
}

function retry() {
  const last = pending.value
  if (last) navigate(last.url, { replaceCurrent: last.replaceCurrent, view: last.viewport })
  else if (entry.value) reload()
}
function retryAfterInstall() {
  const target = pending.value?.url || entry.value?.url
  missing.value = false
  if (target) navigate(target, { replaceCurrent: !pending.value && !!entry.value, view: viewport.value })
}
function reload() { if (entry.value) navigate(entry.value.url, { replaceCurrent: true }) }
function goBack() { cancelPending(); history.value = back(history.value); error.value = ''; missing.value = false }
function goForward() { cancelPending(); history.value = forward(history.value); error.value = ''; missing.value = false }
function setViewport(view) {
  if (view === viewport.value && !error.value) return
  viewport.value = view
  if (entry.value) navigate(entry.value.url, { replaceCurrent: true, view })
}
function openLink(url) { showLinks.value = false; address.value = url; navigate(url) }

function revoke() { if (image.value) URL.revokeObjectURL(image.value); image.value = '' }
async function loadImage() {
  const version = ++imageVersion
  revoke(); imageError.value = ''
  const path = safeImagePath(frame.value?.url)
  if (!entry.value) { imageLoading.value = false; return }
  if (!path) { imageError.value = 'This snapshot has no screenshot.'; imageLoading.value = false; return }
  imageLoading.value = true
  try {
    await ensureSession()
    const response = await fetch(path, { credentials: 'same-origin', headers: authHeaders(), cache: 'no-store' })
    if (!response.ok || !response.headers.get('content-type')?.includes('image/png')) throw new Error('This snapshot has expired. Reload to take a fresh one.')
    const url = URL.createObjectURL(await response.blob())
    if (version === imageVersion) image.value = url
    else URL.revokeObjectURL(url)
  } catch (err) {
    if (version === imageVersion) imageError.value = err.message
  } finally {
    if (version === imageVersion) imageLoading.value = false
  }
}
watch(() => `${entry.value?.id || ''}|${frame.value?.url || ''}`, () => loadImage(), { immediate: true })

// ------------------------------------------------------------------------------------------------ width

let dragStart = null
function onPointerDown(event) {
  if (narrow.value || event.button !== 0) return
  event.preventDefault()
  event.currentTarget.setPointerCapture?.(event.pointerId)
  dragStart = { x: event.clientX, width: width.value }
  dragging.value = true
}
function onPointerMove(event) {
  if (!dragStart) return
  width.value = clampWidth(dragStart.width + (dragStart.x - event.clientX), viewportWidth.value)
}
function onPointerUp() {
  if (!dragStart) return
  dragStart = null; dragging.value = false
  width.value = saveWidth(storage(), width.value, viewportWidth.value)
}
function onDividerKey(event) {
  const next = keyWidth(width.value, event.key, event.shiftKey, viewportWidth.value)
  if (next === null) return
  event.preventDefault()
  width.value = saveWidth(storage(), next, viewportWidth.value)
}

// ------------------------------------------------------------------------------------------------ sheet + layout

function onKeydown(event) {
  if (!narrow.value || !open.value) return
  if (event.key === 'Escape') { event.preventDefault(); close(); return }
  if (event.key !== 'Tab') return
  const items = [...dock.value.querySelectorAll('button:not([disabled]),input,a[href],[tabindex]:not([tabindex="-1"]),summary,pre[tabindex]')]
    .filter(el => el.offsetParent !== null)
  if (!items.length) return
  const first = items[0], last = items.at(-1)
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
}

function applyHost() {
  const host = dock.value?.parentElement
  if (!host) return
  host.style.setProperty('--bp-dock-w', `${width.value}px`)
}
watch([width, open], applyHost)

function onResize() {
  viewportWidth.value = window.innerWidth
  width.value = clampWidth(width.value, viewportWidth.value)
}
function onMedia() { narrow.value = !!media?.matches }

onMounted(() => {
  media = window.matchMedia?.(`(max-width: ${NARROW_BREAKPOINT - 1}px)`) || null
  onMedia()
  media?.addEventListener?.('change', onMedia)
  window.addEventListener('resize', onResize)
  applyHost()
})
onBeforeUnmount(() => {
  cancelPending(); imageVersion++; revoke()
  media?.removeEventListener?.('change', onMedia)
  window.removeEventListener('resize', onResize)
  dock.value?.parentElement?.style.removeProperty('--bp-dock-w')
  histories.set(props.chatId || '', history.value)
})
</script>

<template>
  <div ref="dock" class="bp-dock" :class="{ 'is-open': open, 'is-sheet': narrow, dragging }">
    <button v-if="!open && hasHistory" type="button" class="bp-reopen" aria-label="Show browser panel" title="Show browser panel" @click="openPanel()"><PanelRightOpen :size="15" aria-hidden="true" /><span>Browser</span></button>

    <section v-if="open" ref="panelEl" tabindex="-1" class="bp-panel" :role="narrow ? 'dialog' : 'complementary'" :aria-modal="narrow ? 'true' : undefined" :aria-labelledby="`${id}-title`" @keydown="onKeydown">
      <div v-if="!narrow" class="bp-divider" role="separator" aria-orientation="vertical" tabindex="0" :aria-valuenow="width" :aria-valuemin="bounds.min" :aria-valuemax="bounds.max" aria-label="Resize browser panel" title="Drag or use the arrow keys to resize" @pointerdown="onPointerDown" @pointermove="onPointerMove" @pointerup="onPointerUp" @pointercancel="onPointerUp" @keydown="onDividerKey" />

      <h2 :id="`${id}-title`" class="bp-sr">Browser panel</h2>
      <div class="bp-toolbar" role="group" aria-label="Browser controls">
        <div class="bp-row">
          <button type="button" class="bp-tool" aria-label="Back" title="Back" :disabled="!canBack(history) || loading" @click="goBack"><ArrowLeft :size="16" /></button>
          <button type="button" class="bp-tool" aria-label="Forward" title="Forward" :disabled="!canForward(history) || loading" @click="goForward"><ArrowRight :size="16" /></button>
          <button type="button" class="bp-tool" :aria-label="loading ? 'Taking snapshot' : 'Reload: take a fresh snapshot'" :title="loading ? 'Taking snapshot' : 'Reload'" :disabled="!entry || loading" @click="reload"><LoaderCircle v-if="loading" class="bp-spin" :size="16" /><RotateCw v-else :size="16" /></button>
          <form class="bp-address" :class="{ invalid: addressError }" @submit.prevent="submitAddress">
            <label :for="`${id}-url`" class="bp-sr">Web address</label>
            <Globe :size="14" aria-hidden="true" />
            <input :id="`${id}-url`" ref="urlField" v-model="address" type="text" inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="2048" placeholder="Type a web address" :aria-invalid="!!addressError" :aria-describedby="addressError ? `${id}-url-error` : undefined" @focus="editing = true; $event.target.select()" @blur="editing = false" @keydown.esc="address = entry?.url || ''; addressError = ''; $event.target.blur()" />
          </form>
          <a v-if="external" class="bp-tool" :href="external" target="_blank" rel="noopener noreferrer" aria-label="Open the live page in a new tab" title="Open in a new tab"><ExternalLink :size="16" /></a>
          <button v-else type="button" class="bp-tool" aria-label="Open the live page in a new tab" title="Open in a new tab" disabled><ExternalLink :size="16" /></button>
          <button type="button" class="bp-tool" aria-label="Close browser panel" title="Close" @click="close()"><X :size="16" /></button>
        </div>
        <p v-if="addressError" :id="`${id}-url-error`" class="bp-address-error" role="alert">{{ addressError }}</p>
        <div class="bp-row bp-row-2">
          <div class="bp-seg" role="group" aria-label="Viewport">
            <button v-for="v in VIEWPORTS" :key="v.id" type="button" :aria-label="v.label" :aria-pressed="viewport === v.id" :title="`${v.label} (${v.width} px wide)`" :disabled="loading" @click="setViewport(v.id)"><component :is="icons[v.id]" :size="14" aria-hidden="true" /><span>{{ v.label }}</span></button>
          </div>
          <button v-if="entry?.links?.length" type="button" class="bp-chip" :aria-pressed="showLinks" :disabled="loading" @click="showLinks = !showLinks"><Link2 :size="14" aria-hidden="true" />Links ({{ entry.links.length }})</button>
          <div v-if="frames.length > 1 && !showLinks" class="bp-seg bp-frames" role="group" aria-label="Part of the page">
            <button v-for="(f, i) in frames" :key="f.url" type="button" :aria-pressed="frameIndex === i" @click="frameIndex = i">{{ i === 0 ? 'Top' : 'Scrolled' }}</button>
          </div>
        </div>
      </div>

      <div class="bp-body" tabindex="-1">
        <p class="bp-sr" aria-live="polite">{{ announce }}</p>
        <div v-if="entry && !loading" class="bp-meta">
          <strong :title="entry.title || entry.url">{{ entry.title || displayUrl(entry.url) }}</strong>
          <span :title="entry.url">{{ displayUrl(entry.url) }} · {{ viewportOf(entry.viewport).label }} snapshot<template v-if="entry.status"> · HTTP {{ entry.status }}</template></span>
        </div>

        <BrowserEnableCard v-if="missing" class="bp-state" @ready="retryAfterInstall" />
        <div v-else-if="error" class="bp-state bp-error" role="alert">
          <CircleAlert :size="18" aria-hidden="true" />
          <p>{{ error }}</p>
          <button type="button" class="bp-btn" @click="retry"><RotateCw :size="14" aria-hidden="true" />Try again</button>
        </div>
        <div v-else-if="loading || (imageLoading && !showLinks)" class="bp-skeleton" role="status" :aria-label="loading ? `Taking a snapshot of ${displayUrl(pending?.url)}` : 'Loading snapshot'">
          <p v-if="loading" class="bp-skeleton-note"><LoaderCircle class="bp-spin" :size="14" aria-hidden="true" />Taking a read-only snapshot of {{ displayUrl(pending?.url) }}…</p>
          <span class="bp-sk bp-sk-bar" /><span class="bp-sk bp-sk-hero" /><span class="bp-sk bp-sk-line" /><span class="bp-sk bp-sk-line short" /><span class="bp-sk bp-sk-block" />
        </div>
        <nav v-else-if="showLinks && entry" class="bp-links" aria-label="Links on this page">
          <p>Links on this page. Choosing one takes a new snapshot here.</p>
          <ul><li v-for="(link, i) in entry.links" :key="`${link.url}-${i}`"><button type="button" @click="openLink(link.url)"><span>{{ link.text || displayUrl(link.url) }}</span><small>{{ displayUrl(link.url) }}</small></button></li></ul>
        </nav>
        <div v-else-if="entry && imageError" class="bp-state bp-error" role="alert">
          <ImageIcon :size="18" aria-hidden="true" />
          <p>{{ imageError }}</p>
          <button type="button" class="bp-btn" @click="reload"><RotateCw :size="14" aria-hidden="true" />Take a fresh snapshot</button>
        </div>
        <div v-else-if="entry && image" class="bp-shot" :class="`vp-${entry.viewport}`">
          <img :src="image" :style="{ maxWidth: `${naturalWidth}px` }" :alt="`${frame?.label || 'Page snapshot'} of ${entry.title || displayUrl(entry.url)}`" />
        </div>
        <div v-else-if="!entry" class="bp-empty">
          <Globe :size="26" aria-hidden="true" />
          <p>Type a web address above to take a read-only snapshot of a public page.</p>
          <small>Pages open on the server with JavaScript off. Nothing you do here clicks or types on the live site.</small>
        </div>
      </div>
    </section>
  </div>
</template>

<style>
.direct-chat:has(> .bp-dock){position:relative}
@media (min-width:1024px){
  .direct-chat:has(> .bp-dock.is-open){padding-right:var(--bp-dock-w,480px)}
}
.bp-dock{--bp-pad:10px}
.bp-dock .bp-reopen{position:absolute;top:10px;right:14px;z-index:5;display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border:1px solid var(--line);border-radius:20px;background:var(--panel);color:var(--text);font:inherit;font-size:11px;cursor:pointer;box-shadow:0 2px 10px rgb(20 30 25 / 6%)}
.bp-dock .bp-reopen:hover{background:var(--panel-2)}
.bp-panel{position:absolute;top:0;right:0;bottom:0;width:var(--bp-dock-w,480px);display:flex;flex-direction:column;min-width:0;background:var(--panel);border-left:1px solid var(--line);color:var(--text);z-index:20;animation:bp-in .18s ease-out}
.bp-dock.is-sheet .bp-panel{position:fixed;inset:0;width:100%;border-left:0;z-index:70;animation:bp-sheet .2s ease-out}
.bp-divider{position:absolute;left:-5px;top:0;bottom:0;width:10px;cursor:col-resize;z-index:2;touch-action:none}
.bp-divider::after{content:'';position:absolute;left:4px;top:0;bottom:0;width:2px;background:transparent;transition:background .15s}
.bp-divider:hover::after,.bp-dock.dragging .bp-divider::after,.bp-divider:focus-visible::after{background:var(--accent)}
.bp-divider:focus-visible{outline:none}
.bp-dock.dragging{user-select:none}
.bp-toolbar{display:grid;gap:6px;padding:8px var(--bp-pad);border-bottom:1px solid var(--line);background:var(--panel)}
.bp-row{display:flex;align-items:center;gap:4px;min-width:0}
.bp-row-2{gap:8px;flex-wrap:wrap}
.bp-dock .bp-tool{display:grid;place-items:center;width:32px;height:32px;flex-shrink:0;border:0;border-radius:8px;background:transparent;color:var(--text);cursor:pointer}
.bp-dock .bp-tool:hover:not(:disabled){background:var(--panel-2)}
.bp-dock .bp-tool:disabled{color:var(--muted);opacity:.55;cursor:default}
.bp-dock .bp-address{flex:1;min-width:0;display:flex;align-items:center;gap:7px;height:32px;padding:0 10px;margin:0 4px;border:1px solid var(--line);border-radius:16px;background:var(--panel-2);color:var(--muted)}
.bp-dock .bp-address:focus-within{border-color:var(--accent);background:var(--panel)}
.bp-dock .bp-address.invalid{border-color:var(--no,#b42318)}
.bp-dock .bp-address svg{flex-shrink:0}
.bp-dock .bp-address input{flex:1;min-width:0;border:0;background:transparent;color:var(--text);font:inherit;font-size:12px;outline:none;text-overflow:ellipsis}
.bp-address-error{margin:0 0 0 110px;font-size:11px;color:var(--no,#b42318)}
.bp-dock .bp-seg{display:inline-flex;padding:2px;border:1px solid var(--line);border-radius:9px;background:var(--panel-2)}
.bp-dock .bp-seg button{display:inline-flex;align-items:center;gap:5px;min-height:26px;padding:3px 8px;border:0;border-radius:7px;background:transparent;color:var(--muted);font:inherit;font-size:11px;cursor:pointer}
.bp-dock .bp-seg button[aria-pressed=true]{background:var(--panel);color:var(--text);box-shadow:0 1px 3px rgb(20 30 25 / 10%)}
.bp-dock .bp-seg button:disabled{cursor:default;opacity:.6}
.bp-dock .bp-chip{display:inline-flex;align-items:center;gap:5px;min-height:30px;padding:3px 9px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--text);font:inherit;font-size:11px;cursor:pointer}
.bp-dock .bp-chip[aria-pressed=true]{background:var(--panel-2);border-color:var(--accent)}
.bp-frames{margin-left:auto}
.bp-body{flex:1;min-height:0;overflow:auto;background:var(--panel-2);outline:none}
.bp-meta{display:grid;gap:2px;padding:9px 12px;border-bottom:1px solid var(--line);background:var(--panel);min-width:0}
.bp-meta strong{font-size:12px;font-weight:550;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bp-meta span{font-size:10px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bp-shot{padding:10px}.bp-shot img{display:block;width:100%;height:auto;margin:0 auto;border:1px solid var(--line);border-radius:6px;background:#fff}
.bp-state{margin:14px}
.bp-error{display:grid;justify-items:start;gap:8px;padding:14px;border:1px solid var(--line);border-radius:12px;background:var(--panel);font-size:13px;line-height:1.6}
.bp-error p{margin:0;overflow-wrap:anywhere}.bp-error svg{color:var(--no,#b42318)}
.bp-dock .bp-btn{display:inline-flex;align-items:center;gap:7px;min-height:32px;padding:6px 12px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--text);font:inherit;font-size:12px;cursor:pointer}.bp-dock .bp-btn:hover{background:var(--panel-2)}
.bp-skeleton{display:grid;gap:10px;padding:14px}
.bp-skeleton-note{display:flex;align-items:center;gap:8px;margin:0 0 4px;font-size:12px;color:var(--muted);overflow-wrap:anywhere}
.bp-sk{display:block;border-radius:6px;background:linear-gradient(90deg,var(--panel) 0%,var(--line) 50%,var(--panel) 100%);background-size:200% 100%;animation:bp-shimmer 1.3s ease-in-out infinite}
.bp-sk-bar{height:22px}.bp-sk-hero{height:170px}.bp-sk-line{height:12px}.bp-sk-line.short{width:60%}.bp-sk-block{height:110px}
.bp-dock .bp-links{padding:12px}.bp-links>p{margin:0 0 8px;font-size:11px;color:var(--muted)}
.bp-dock .bp-links ul{list-style:none;margin:0;padding:0;display:grid;gap:4px}
.bp-dock .bp-links button{display:grid;gap:2px;width:100%;padding:8px 10px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--text);font:inherit;text-align:left;cursor:pointer;min-width:0}
.bp-dock .bp-links button:hover{border-color:var(--accent)}
.bp-dock .bp-links span{font-size:12px;overflow-wrap:anywhere}.bp-dock .bp-links small{font-size:10px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bp-empty{display:grid;justify-items:center;gap:8px;padding:48px 24px;text-align:center;color:var(--muted)}
.bp-empty p{margin:0;font-size:13px;color:var(--text);max-width:280px;line-height:1.6}.bp-empty small{font-size:11px;max-width:280px;line-height:1.6}
.bp-panel :focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.bp-panel:focus{outline:none}
.bp-panel .bp-address :focus-visible{outline:none}
.bp-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;margin:0}
.bp-spin{animation:bp-spin 1s linear infinite}
@keyframes bp-in{from{opacity:0;transform:translateX(16px)}to{opacity:1;transform:none}}
@keyframes bp-sheet{from{opacity:0;transform:translateY(24px)}to{opacity:1;transform:none}}
@keyframes bp-shimmer{from{background-position:100% 0}to{background-position:-100% 0}}
@media (max-width:1023px){.bp-dock .bp-reopen{top:auto;bottom:118px;right:12px}}
@media (max-width:420px){.bp-dock .bp-seg button span{display:none}.bp-dock .bp-seg button{padding:4px 9px}}
@media (prefers-reduced-motion:reduce){.bp-panel,.bp-dock.is-sheet .bp-panel{animation:none}.bp-sk{animation:none}.bp-divider::after{transition:none}}
</style>
