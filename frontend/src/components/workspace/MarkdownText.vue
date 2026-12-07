<template><div class="chat-markdown" @click="openInChat" v-html="safeHtml"></div></template>
<script setup>
import { computed } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { useRouter } from 'vue-router'
import { appLinkTarget, useChatNav } from '../../workspace/chatNav.js'
const props = defineProps({ text: { type: String, default: '' } })
const safeHtml = computed(() => DOMPurify.sanitize(marked.parse(props.text, { breaks: true, gfm: true }), { FORBID_TAGS: ['style', 'iframe', 'form', 'input', 'button', 'svg', 'img'], FORBID_ATTR: ['style'] }))
// [chat-inline] in the chat, a link to a saved run (/workspace/runs/<name>?tab=.. or /?run=<name>&show=..) opens the
// run here at that tab; another page of this app opens through the router instead of reloading the whole app
const nav = useChatNav()
const router = useRouter()
function openInChat(event) {
  if (!nav || event.defaultPrevented || event.button > 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  const link = event.target?.closest?.('a[href]')
  if (!link || (link.target && link.target !== '_self')) return
  const target = appLinkTarget(link.getAttribute('href'), location.origin)
  if (!target) return
  if (target.run) { if (nav.openRun(target.run, target.tab)) event.preventDefault(); return }
  // only a real page of the app goes through the router; anything it does not know (a download, /health) is the
  // browser's to open
  if (target.path && isAppPage(target.path)) { event.preventDefault(); router.push(target.path) }
}
function isAppPage(path) {
  try {
    const r = router?.resolve(path)
    return !!r && r.matched.length > 0 && r.name !== 'NotFound'
  } catch { return false }
}
</script>
<style scoped>
.chat-markdown{overflow-wrap:anywhere;line-height:1.8}.chat-markdown :deep(p+p){margin-top:12px}.chat-markdown :deep(h1),.chat-markdown :deep(h2),.chat-markdown :deep(h3){font-size:1.1em;font-weight:600;margin:18px 0 8px}.chat-markdown :deep(ul),.chat-markdown :deep(ol){padding-left:22px;margin:10px 0;list-style:revert}.chat-markdown :deep(li+li){margin-top:5px}.chat-markdown :deep(pre){background:var(--panel-2);padding:14px;border:1px solid var(--line);border-radius:8px;white-space:pre-wrap;margin:12px 0}.chat-markdown :deep(code){font-size:.9em;background:var(--panel-2);padding:2px 4px;border-radius:4px}.chat-markdown :deep(a){text-decoration:underline;color:var(--accent)}.chat-markdown :deep(table){display:block;overflow:auto;border-collapse:collapse;margin:12px 0}.chat-markdown :deep(th),.chat-markdown :deep(td){padding:8px 12px;border-bottom:1px solid var(--line);text-align:left}.chat-markdown :deep(blockquote){padding-left:14px;border-left:3px solid var(--line);color:var(--muted);margin:12px 0}
</style>
