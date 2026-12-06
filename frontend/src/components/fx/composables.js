// Shared reactive state for the fx components.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { REDUCED_MOTION_QUERY, prefersReducedMotion } from './motion.js'

// Starts reduced until mounted, so server or first paint never animates before we know the preference.
const systemReduced = ref(true)
let listeners = 0
let media = null
const onChange = () => { systemReduced.value = prefersReducedMotion() }

/** Set to true or false to override the system setting (the dev gallery uses it); null follows the system. */
export const forcedReducedMotion = ref(null)

/** Reactive "the user prefers reduced motion". One media listener is shared by every component. */
export function useReducedMotion() {
  const reduced = ref(true)
  const update = () => { reduced.value = forcedReducedMotion.value ?? systemReduced.value }
  const stopForced = watch([forcedReducedMotion, systemReduced], update)
  onMounted(() => {
    if (!listeners++ && typeof window !== 'undefined' && window.matchMedia) {
      media = window.matchMedia(REDUCED_MOTION_QUERY)
      media.addEventListener?.('change', onChange)
    }
    onChange()
    update()
  })
  onBeforeUnmount(() => {
    stopForced()
    if (!--listeners && media) { media.removeEventListener?.('change', onChange); media = null }
  })
  return reduced
}

/** Observer options for content that must never stay hidden: any visible pixel counts, even at the very page end. */
export const EDGE_SAFE_VIEW = Object.freeze({ rootMargin: '0px', threshold: 0 })

/**
 * What an IntersectionObserver callback means for the in-view flag: { seen } is the new value (undefined = keep),
 * { stop } says to disconnect. Pure, so it is tested without a browser.
 */
export function inViewStep(entries, once) {
  const hit = (entries || []).some(e => e.isIntersecting || e.intersectionRatio > 0)
  if (hit) return { seen: true, stop: Boolean(once) }
  return { seen: once ? undefined : false, stop: false }
}

/** True once the element has been seen (or immediately where IntersectionObserver is missing). */
export function useInView(target, { once = true, rootMargin = '0px 0px -24px 0px', threshold = 0.05 } = {}) {
  const inView = ref(false)
  let observer = null
  onMounted(() => {
    const el = target.value?.$el || target.value
    if (!el || typeof IntersectionObserver === 'undefined') { inView.value = true; return }
    observer = new IntersectionObserver(entries => {
      const { seen, stop } = inViewStep(entries, once)
      if (seen !== undefined) inView.value = seen
      if (stop) observer?.disconnect()
    }, { rootMargin, threshold })
    observer.observe(el)
  })
  onBeforeUnmount(() => observer?.disconnect())
  return inView
}

/** Pause animations while the page is hidden, so background tabs do no work. */
export function usePageVisible() {
  const visible = ref(true)
  const onVis = () => { visible.value = document.visibilityState !== 'hidden' }
  onMounted(() => { onVis(); document.addEventListener('visibilitychange', onVis) })
  onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVis))
  return visible
}
