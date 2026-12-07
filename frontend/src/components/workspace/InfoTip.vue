<template>
  <Popover>
    <PopoverTrigger as-child>
      <button type="button" class="mm-infotip" :aria-label="label"><Info aria-hidden="true" /></button>
    </PopoverTrigger>
    <PopoverContent class="ws-overlay mm-infotip-body" :data-theme="theme" side="top" align="start" :side-offset="6" :collision-padding="12">
      <slot />
    </PopoverContent>
  </Popover>
</template>

<script setup>
// A small (i) button that opens help text on click, tap or Enter, and closes on Escape or outside click. Used instead
// of footnotes under fields; the text is announced as the popover's content when it opens.
import { Info } from 'lucide-vue-next'
import { Popover, PopoverContent, PopoverTrigger } from '../ui/popover'

defineProps({ label: { type: String, required: true }, theme: { type: String, default: 'light' } })
</script>

<style scoped>
.mm-infotip { display: inline-grid; place-items: center; width: 24px; height: 24px; min-height: 0; padding: 0; margin: -4px 0; border: 0; border-radius: 999px; background: transparent; color: var(--muted); cursor: pointer; vertical-align: middle; }
.mm-infotip svg { width: 15px; height: 15px; }
.mm-infotip:hover { color: var(--text); background: color-mix(in srgb, var(--muted) 12%, transparent); }
.mm-infotip:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.mm-infotip[data-state='open'] { color: var(--accent); }
@media (pointer: coarse) { .mm-infotip { width: 32px; height: 32px; margin: -8px -4px; } }
:global(.mm-infotip-body) { width: min(300px, calc(100vw - 32px)) !important; padding: 10px 12px !important; border: 1px solid var(--line) !important; border-radius: 10px !important; background: var(--panel) !important; color: var(--text) !important; font-size: 12.5px; line-height: 1.55; font-weight: 400; box-shadow: 0 8px 24px rgb(0 0 0 / 14%); z-index: 80; }
:global(.mm-infotip-body p) { margin: 0; }
:global(.mm-infotip-body p + p) { margin-top: 6px; }
:global(.mm-infotip-body a) { color: var(--accent); text-decoration: underline; text-underline-offset: 3px; }
</style>
