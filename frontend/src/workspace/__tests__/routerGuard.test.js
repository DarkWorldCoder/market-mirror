import test from 'node:test'
import assert from 'node:assert/strict'
import { AUTH_PAGES, guardRoute, installAuthGuard, sessionEndRedirect } from '../../router/guard.js'

const local = { mode: 'local', account: null }
const signedOut = { mode: 'accounts', account: null }
const signedIn = { mode: 'accounts', account: { email: 'a@example.com' } }

test('local mode never shows the sign-in pages', () => {
  for (const name of AUTH_PAGES) assert.deepEqual(guardRoute({ name, fullPath: '/login' }, local), { path: '/' })
  assert.equal(guardRoute({ name: 'WorkspacePage', fullPath: '/workspace/dashboard' }, local), true)
  assert.equal(guardRoute({ name: 'Home', fullPath: '/' }, null), true)
})

test('team mode sends a signed-out person to sign-in with a way back', () => {
  assert.deepEqual(guardRoute({ name: 'WorkspaceRun', fullPath: '/workspace/runs/a?tab=people' }, signedOut), { name: 'Login', query: { next: '/workspace/runs/a?tab=people' } })
  assert.deepEqual(guardRoute({ name: 'Home', fullPath: '/' }, signedOut), { name: 'Login', query: {} })
  assert.equal(guardRoute({ name: 'Signup', fullPath: '/signup' }, signedOut), true)
  assert.equal(guardRoute({ name: 'Join', fullPath: '/join?token=x' }, signedOut), true)
})

test('a signed-in person skips sign-in and sign-up but can still open an invitation', () => {
  assert.deepEqual(guardRoute({ name: 'Login', fullPath: '/login' }, signedIn), { path: '/' })
  assert.deepEqual(guardRoute({ name: 'Signup', fullPath: '/signup' }, signedIn), { path: '/' })
  assert.equal(guardRoute({ name: 'Join', fullPath: '/join?token=x' }, signedIn), true)
  assert.equal(guardRoute({ name: 'WorkspacePage', fullPath: '/workspace/reports' }, signedIn), true)
})

test('a session that ends mid-page goes to sign-in, marked expired when it timed out', () => {
  const here = { name: 'WorkspacePage', fullPath: '/workspace/compare?a=x' }
  assert.deepEqual(sessionEndRedirect(here, signedOut), { name: 'Login', query: { next: '/workspace/compare?a=x' } })
  assert.deepEqual(sessionEndRedirect(here, signedOut, { expired: true }), { name: 'Login', query: { next: '/workspace/compare?a=x', expired: '1' } })
  assert.equal(sessionEndRedirect(here, signedIn), null)
  assert.equal(sessionEndRedirect(here, local), null)
  assert.equal(sessionEndRedirect({ name: 'Join', fullPath: '/join' }, signedOut), null)
  // before the first navigation finishes, beforeEach decides
  assert.equal(sessionEndRedirect({ fullPath: '/' }, signedOut, { started: false }), null)
})

test('installAuthGuard waits for the account, then applies the rules', async () => {
  let before = null, watcher = null
  const replaced = []
  const START = { fullPath: '/' }
  const router = {
    currentRoute: { value: START },
    beforeEach: (fn) => { before = fn },
    replace: (to) => replaced.push(to)
  }
  const account = { value: signedOut }
  let release
  const ready = new Promise((r) => { release = r })
  installAuthGuard(router, { ready, account, sessionEnded: { value: true }, watch: (_src, fn) => { watcher = fn }, startLocation: START })
  const pending = before({ name: 'Home', fullPath: '/workspace/reports' })
  release()
  assert.deepEqual(await pending, { name: 'Login', query: { next: '/workspace/reports' } })
  watcher(signedOut)
  assert.equal(replaced.length, 0, 'no redirect from the watcher before the first navigation')
  router.currentRoute.value = { name: 'WorkspacePage', fullPath: '/workspace/dashboard' }
  watcher(signedOut)
  assert.deepEqual(replaced, [{ name: 'Login', query: { next: '/workspace/dashboard', expired: '1' } }])
})
