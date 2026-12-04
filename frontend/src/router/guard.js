// Who may open which page, as pure functions so the rules can be unit tested without a browser or a router.
// router/index.js wires them into beforeEach and the session watcher.

export const AUTH_PAGES = new Set(['Login', 'Signup', 'Join'])

/**
 * Where a navigation goes, given the account state from GET /api/auth/session (`{ mode, account }`).
 * Local mode never shows the sign-in pages. Team mode sends a signed-out person to sign-in with a way back
 * (`next`), and a signed-in person away from sign-in and sign-up (Join stays open: an invitation can be for
 * another workspace). Returns `true` to continue or a route location to redirect to.
 */
export function guardRoute(to, state) {
  const s = state || {}
  if (s.mode !== 'accounts') return AUTH_PAGES.has(to?.name) ? { path: '/' } : true
  if (!s.account && !AUTH_PAGES.has(to?.name)) {
    const back = to?.fullPath && to.fullPath !== '/' ? { next: to.fullPath } : {}
    return { name: 'Login', query: back }
  }
  if (s.account && (to?.name === 'Login' || to?.name === 'Signup')) return { path: '/' }
  return true
}

/**
 * A session that ended without a navigation (14 days, password change, removal): where to send the person, or
 * null to stay. `started` is false before the first navigation finishes (the route is START_LOCATION); beforeEach
 * handles that case, or /signup and /join on a fresh team server would be sent to sign-in.
 */
export function sessionEndRedirect(current, state, { started = true, expired = false } = {}) {
  const s = state || {}
  if (s.mode !== 'accounts' || s.account) return null
  if (!started || AUTH_PAGES.has(current?.name)) return null
  return { name: 'Login', query: { next: current?.fullPath || '/', ...(expired ? { expired: '1' } : {}) } }
}

/** Attach both rules to a router. `ready` resolves once the account is known; `account` and `sessionEnded` are refs. */
export function installAuthGuard(router, { ready, account, sessionEnded, watch, startLocation }) {
  router.beforeEach(async (to) => {
    await ready
    return guardRoute(to, account.value)
  })
  watch(account, (state) => {
    const current = router.currentRoute.value
    const next = sessionEndRedirect(current, state, { started: current !== startLocation, expired: !!sessionEnded?.value })
    if (next) router.replace(next)
  })
}
