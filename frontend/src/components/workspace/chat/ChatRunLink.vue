<template>
  <!-- A link to a saved run. Inside the chat it is a button that opens the run's card in the conversation; on a
       normal page (no chat navigator) it stays a RouterLink to the run page. -->
  <button v-if="nav" type="button" class="chat-run-link" v-bind="$attrs" @click="nav.openRun(run, tab)"><slot /></button>
  <RouterLink v-else :to="`/workspace/runs/${encodeURIComponent(run)}`" v-bind="$attrs"><slot /></RouterLink>
</template>

<script setup>
import { RouterLink } from 'vue-router'
import { useChatNav } from '../../../workspace/chatNav.js'

defineOptions({ inheritAttrs: false })
defineProps({ run: { type: String, required: true }, tab: { type: String, default: 'results' } })
const nav = useChatNav()
</script>

<style scoped>
.chat-run-link { padding: 0; border: 0; background: none; color: inherit; font: inherit; text-align: inherit; cursor: pointer; }
.chat-run-link:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 4px; }
</style>
