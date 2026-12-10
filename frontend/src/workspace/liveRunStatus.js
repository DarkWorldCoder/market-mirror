// One status poll per running run, shared by every Live now panel on screen. A chat can show several overview cards;
// without this each card polled every run every 10 s and fired its own "finished" notice. Now each run name has one
// timer, one request at a time and one mm-run-finished event, however many panels watch it.
import { reactive } from 'vue'
import { liveStage, stillRunning } from './overviewInsights.js'

/**
 * A store of run statuses. Dependencies are injectable for tests:
 *   fetchStatus(name) -> Promise<status>, dispatch(name, title) for a finished run, isHidden() to pause in background
 *   tabs, setTimer/clearTimer for the interval.
 * watch(run, onChange) starts (or joins) the poll for run.name and returns an unwatch function. onChange gets
 * { name, title, kind: 'stage' | 'finished' | 'done', stage }: a stage change or a finish seen after the first
 * status, and 'done' once when the run is not running.
 */
export function createRunStatusStore({
  fetchStatus,
  dispatch = () => {},
  isHidden = () => typeof document !== 'undefined' && document.hidden,
  setTimer = (fn, ms) => setInterval(fn, ms),
  clearTimer = (t) => clearInterval(t),
  interval = 10000
} = {}) {
  const statuses = reactive({})
  const runs = new Map()   // name -> { run, timer, inflight, listeners: Set }

  async function poll(name) {
    const entry = runs.get(name)
    if (!entry || entry.inflight || isHidden()) return
    entry.inflight = true
    try {
      const next = await fetchStatus(name)
      const before = statuses[name]
      statuses[name] = next
      if (!runs.has(name)) return
      const run = entry.run
      const notify = (kind) => { for (const fn of entry.listeners) fn({ name, title: run.title || name, kind, stage: liveStage(next, run) }) }
      if (before && liveStage(before, run) !== liveStage(next, run)) notify('stage')
      if (before && stillRunning(before) && !stillRunning(next)) {
        dispatch(name, run.title || name)
        notify('finished')
      }
      // not running (any more): the panel refreshes its list once
      if (!stillRunning(next) && !entry.done) { entry.done = true; notify('done') }
    } catch { /* keep the last known status; the next poll retries */ } finally {
      entry.inflight = false
    }
  }

  function watch(run, onChange) {
    const name = run?.name
    if (!name) return () => {}
    let entry = runs.get(name)
    if (!entry) {
      entry = { run, timer: null, inflight: false, count: 0, listeners: new Set() }
      runs.set(name, entry)
      entry.timer = setTimer(() => poll(name), interval)
      poll(name)
    } else {
      entry.run = { ...entry.run, ...run }
    }
    entry.count++
    if (onChange) entry.listeners.add(onChange)
    let stopped = false
    return () => {
      const e = runs.get(name)
      if (stopped || !e) return
      stopped = true
      if (onChange) e.listeners.delete(onChange)
      if (--e.count <= 0) { clearTimer(e.timer); runs.delete(name) }
    }
  }

  return { statuses, watch, poll, active: () => [...runs.keys()] }
}

let shared = null
/** The app's one store (created on first use, so tests and server-side imports do not start timers). */
export function liveRunStatus() {
  if (!shared) {
    shared = createRunStatusStore({
      fetchStatus: async (name) => (await import('./api.js')).api(`/api/runs/${encodeURIComponent(name)}/status`),
      dispatch: (name, title) => window.dispatchEvent(new CustomEvent('mm-run-finished', { detail: { name, title } }))
    })
  }
  return shared
}
