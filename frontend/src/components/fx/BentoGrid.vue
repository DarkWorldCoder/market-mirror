<!--
  Ported to Vue from Magic UI's Bento Grid (https://magicui.design/docs/components/bento-grid).
  Magic UI is MIT licensed, Copyright (c) Magic UI; see LICENSE-magicui.md in this folder.
  Changes: rows size to their content (no fixed 22rem), one column below 760 px. Fill it with BentoCard.
-->
<template>
  <div class="fx-bento" :style="{ '--fx-bento-cols': cols, '--fx-bento-row': rowHeight }"><slot /></div>
</template>

<script setup>
defineProps({
  cols: { type: Number, default: 3 },
  /** Minimum row height, any CSS length. */
  rowHeight: { type: String, default: '9rem' },
})
</script>

<style scoped>
.fx-bento { display: grid; width: 100%; min-width: 0; gap: 14px; grid-template-columns: repeat(var(--fx-bento-cols), minmax(0, 1fr)); grid-auto-rows: minmax(var(--fx-bento-row), auto); }
@media (max-width: 760px) { .fx-bento { grid-template-columns: minmax(0, 1fr); } .fx-bento > :deep(*) { grid-column: auto !important; grid-row: auto !important; } }
</style>
