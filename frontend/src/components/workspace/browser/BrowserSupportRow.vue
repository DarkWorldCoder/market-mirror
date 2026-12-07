<script setup>
// [browser-panel] The "Browser preview" row on the Connections page: readiness, the install button and its progress.
import { computed, ref } from 'vue'
import { Globe } from 'lucide-vue-next'
import BrowserEnableCard from './BrowserEnableCard.vue'

const status = ref(null)
const badge = computed(() => !status.value ? { tone: 'idle', label: 'Checking' }
  : status.value.ready ? { tone: 'ok', label: 'Ready' } : { tone: 'info', label: 'Not set up' })
</script>

<template>
  <section class="mm-conn-browser" aria-labelledby="mm-conn-browser-title">
    <div class="mm-conn-card-top">
      <span class="mm-conn-icon"><Globe aria-hidden="true" /></span>
      <div class="mm-conn-body">
        <div class="mm-conn-title"><h2 id="mm-conn-browser-title">Browser preview</h2><span class="mm-badge" :class="badge.tone">{{ badge.label }}</span></div>
        <p class="mm-conn-meta">Read-only snapshots of public pages in chat and in the browser panel. Pages open on the server with JavaScript off.</p>
        <BrowserEnableCard compact :auto-retry="false" @status="status = $event" />
      </div>
    </div>
  </section>
</template>

<style>
.mm-conn-browser{margin-top:22px;padding:16px;border:1px solid var(--line);border-radius:12px;background:var(--panel)}
.mm-conn-browser h2{font-size:14px;font-weight:550;margin:0}
.mm-conn-browser .mm-conn-meta{margin-bottom:10px}
</style>
