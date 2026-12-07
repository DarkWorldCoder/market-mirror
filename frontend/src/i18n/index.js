import { createI18n } from 'vue-i18n'
import languages from '../../../locales/languages.json'

const localeFiles = import.meta.glob('../../../locales/!(languages).json', { eager: true })

const messages = {}
const availableLocales = []

for (const path in localeFiles) {
  const key = path.match(/\/([^/]+)\.json$/)[1]
  if (languages[key]) {
    messages[key] = localeFiles[path].default
    availableLocales.push({ key, label: languages[key].label })
  }
}

// English unless the person chose another language here, or their browser asks for one we ship (Chinese today).
// A saved choice wins; otherwise the first browser language whose primary tag matches a shipped locale.
function startLocale() {
  const shipped = new Set(Object.keys(messages))
  let saved = null
  try { saved = localStorage.getItem('locale') } catch { /* storage blocked: fall through to the browser */ }
  if (saved && shipped.has(saved)) return saved
  const wanted = typeof navigator === 'undefined' ? [] : (navigator.languages?.length ? navigator.languages : [navigator.language])
  for (const tag of wanted) {
    const primary = String(tag || '').toLowerCase().split('-')[0]
    if (primary && primary !== 'en' && shipped.has(primary)) return primary
    if (primary === 'en') break
  }
  return 'en'
}

const i18n = createI18n({
  legacy: false,
  locale: startLocale(),
  fallbackLocale: 'en',
  messages
})

export { availableLocales }
export default i18n
