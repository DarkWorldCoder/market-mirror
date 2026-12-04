<!--
  Dev-only gallery for the fx components at /workspace/dev/fx (see routes.js). Query: ?theme=light|dark|both
  (default both) and ?motion=reduce to force the reduced-motion path without changing the system setting.
-->
<template>
  <div class="fx-gallery">
    <header class="fx-gallery__bar">
      <h1>Animated components</h1>
      <p>Dev gallery for <code>components/fx</code>. Simulated sample numbers.</p>
      <div class="fx-gallery__controls" role="group" aria-label="Gallery options">
        <label>Theme
          <select :value="theme" @change="setQuery({ theme: $event.target.value })">
            <option value="both">Light and dark</option><option value="light">Light</option><option value="dark">Dark</option>
          </select>
        </label>
        <label><input type="checkbox" :checked="forcedReduce" @change="setQuery({ motion: $event.target.checked ? 'reduce' : undefined })" /> Force reduced motion</label>
      </div>
    </header>
    <main class="fx-gallery__panes">
      <FxGalleryPane v-for="t in themes" :key="t" :theme="t" />
    </main>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import '../../assets/workspace.css'
import '../../assets/workspace-theme.css'
import FxGalleryPane from './FxGalleryPane.vue'
import { forcedReducedMotion } from './composables.js'

const route = useRoute()
const router = useRouter()
const theme = computed(() => (['light', 'dark'].includes(route.query.theme) ? route.query.theme : 'both'))
const themes = computed(() => (theme.value === 'both' ? ['light', 'dark'] : [theme.value]))
const forcedReduce = computed(() => route.query.motion === 'reduce')
watch(forcedReduce, v => { forcedReducedMotion.value = v ? true : null }, { immediate: true })
onBeforeUnmount(() => { forcedReducedMotion.value = null })
function setQuery(patch) { router.replace({ query: { ...route.query, ...patch } }) }
</script>

<style scoped>
.fx-gallery { min-height: 100dvh; background: #e9eaf2; font-family: 'Geist', ui-sans-serif, system-ui, sans-serif; color: #242536; }
.fx-gallery__bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 20px; padding: 16px; border-bottom: 1px solid #d4d6e3; background: #f6f6fb; }
.fx-gallery__bar h1 { font-size: 18px; margin: 0; }
.fx-gallery__bar p { margin: 0; font-size: 13px; color: #555a70; }
.fx-gallery__controls { display: flex; flex-wrap: wrap; gap: 8px 16px; margin-left: auto; font-size: 13px; }
.fx-gallery__controls label { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; }
.fx-gallery__controls select { border: 1px solid #c9ccdb; border-radius: 6px; padding: 4px 6px; background: #fff; }
.fx-gallery__panes { display: grid; gap: 0; }
@media (min-width: 1300px) { .fx-gallery__panes:has(> :nth-child(2)) { grid-template-columns: 1fr 1fr; } }
</style>
