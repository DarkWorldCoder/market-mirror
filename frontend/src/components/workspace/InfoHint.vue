<script setup>
// One small (i) button per section: method notes, sources and counting rules live here instead of as small print.
// The popover is teleported out of the workspace, so it takes the theme from `theme` or, when that is not passed,
// from the nearest [data-theme] around the button at the moment it opens.
import { ref } from 'vue'
import { Info } from 'lucide-vue-next'
import { Popover, PopoverContent, PopoverTrigger } from '../ui/popover'
const props = defineProps({ label: { type: String, default: 'More information' }, theme: { type: String, default: '' } })
const trigger = ref(null)
const shownTheme = ref(props.theme || 'light')
function onOpen(open) {
  if (!open) return
  const el = trigger.value?.$el || trigger.value
  shownTheme.value = props.theme || el?.closest?.('[data-theme]')?.getAttribute('data-theme') || (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light')
}
</script>
<template><Popover @update:open="onOpen"><PopoverTrigger as-child><button ref="trigger" type="button" class="settings-info-trigger" :aria-label="label"><Info :size="16" aria-hidden="true" /></button></PopoverTrigger><PopoverContent class="ws-overlay settings-info-popover" :data-theme="shownTheme" align="end" side="top"><p><slot /></p></PopoverContent></Popover></template>
<style scoped>
.settings-info-trigger{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;margin:-4px -4px -4px 0;padding:0;flex-shrink:0;border:0;border-radius:7px;background:transparent;color:var(--muted);cursor:pointer}.settings-info-trigger:hover{background:var(--panel-2);color:var(--text)}.settings-info-trigger:focus-visible{outline:2px solid var(--accent);outline-offset:2px}:global(.settings-info-popover){width:min(320px,calc(100vw - 32px));padding:16px!important;border:1px solid var(--line)!important;border-radius:12px!important;background:var(--panel)!important;color:var(--text)!important;z-index:100!important}.settings-info-popover p{font-size:13px;line-height:1.6;margin:0}
</style>
