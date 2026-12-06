import './components/workspace/modal-controls.css'
import { createApp, watch } from 'vue'
import App from './App.vue'
import './assets/design-system.css'
import router, { accountReady } from './router'
import i18n from './i18n'
import { ensureSession } from './workspace/api'
import { initializeCloud } from './workspace/cloud'
import { loadCustomSkills } from './workspace/featureCatalog'
import { startWorkspaceData, watchAccount } from './workspace/workspaceData'
import { setFormatLocale } from './workspace/format'
import { signedIn } from './workspace/account'

const app = createApp(App)

// The workspace, /start and sign-in are English only; just the legacy MiroFish pages are translated. So the page
// language (what screen readers speak) and the number and date locale follow vue-i18n only on those pages.
const LEGACY_I18N_PAGES = new Set(['LegacyHome', 'Process', 'Simulation', 'SimulationRun', 'Report', 'Interaction'])
watch([i18n.global.locale, () => router.currentRoute.value.name], ([locale, page]) => {
  const lang = LEGACY_I18N_PAGES.has(page) ? (locale || 'en') : 'en'
  setFormatLocale(lang)
  document.documentElement.lang = lang
}, { immediate: true })

app.use(router)
app.use(i18n)

accountReady
  .then(() => Promise.allSettled([ensureSession(), initializeCloud()]))
  .then(() => { watchAccount(); startWorkspaceData(); return signedIn.value ? undefined : loadCustomSkills().catch(() => {}) })
  .then(() => app.mount('#app'))
