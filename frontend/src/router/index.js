import { watch } from 'vue'
import { createRouter, createWebHistory, START_LOCATION } from 'vue-router'
const LegacyHome = () => import('../views/LegacyHome.vue')
const Process = () => import('../views/MainView.vue')
const SimulationView = () => import('../views/SimulationView.vue')
const SimulationRunView = () => import('../views/SimulationRunView.vue')
const ReportView = () => import('../views/ReportView.vue')
const InteractionView = () => import('../views/InteractionView.vue')
const Workspace = () => import('../views/Workspace.vue')
const AuthView = () => import('../views/AuthView.vue')
import { account, loadAccount, sessionEnded } from '../workspace/account.js'
import { fxRoutes } from '../components/fx/routes.js'
import { installAuthGuard } from './guard.js'

// Known before the first page renders: local mode, or team mode with or without someone signed in.
export const accountReady = loadAccount()

// The app mounts only after the account and session answer. If that takes a moment, show a
// quiet loading screen in #app instead of a blank window; mounting replaces it (SH9).
function showBootScreen() {
  const host = typeof document !== 'undefined' && document.getElementById('app')
  if (!host || host.childElementCount) return
  let dark = false
  try { const saved = localStorage.getItem('mm-theme'); dark = saved ? saved === 'dark' : !!window.matchMedia?.('(prefers-color-scheme: dark)').matches } catch { /* light */ }
  const boot = document.createElement('div')
  boot.className = 'mm-boot'
  boot.dataset.theme = dark ? 'dark' : 'light'
  boot.setAttribute('role', 'status')
  boot.innerHTML = '<span class="mm-boot-spinner" aria-hidden="true"></span><span>Loading MarketMirror…</span>'
  host.appendChild(boot)
}
if (typeof window !== 'undefined') setTimeout(showBootScreen, 250)

// Run links live in links.js; re-exported here for existing imports.
export { runLink, runPageLink } from './links.js'

const routes = [
  // Dev-only gallery of the animated components (empty in production builds).
  ...fxRoutes,
  {
    path: '/',
    name: 'Home',
    component: Workspace
  },
  // Guided setup renders inside the workspace shell (sidebar, top bar, settings dialog).
  { path: '/start', name: 'Start', component: Workspace },
  { path: '/app', redirect: '/' },
  { path: '/workflows/:workflowId', name: 'Workflow', component: Workspace },
  { path: '/legacy', name: 'LegacyHome', component: LegacyHome },
  { path: '/workspace', name: 'Workspace', component: Workspace },
  { path: '/workspace/runs/:run', name: 'WorkspaceRun', component: Workspace },
  { path: '/workspace/:page(dashboard|chat|reports|projects|skills|connectors|compare|team)', name: 'WorkspacePage', component: Workspace },
  { path: '/login', name: 'Login', component: AuthView, props: { mode: 'login' } },
  { path: '/signup', name: 'Signup', component: AuthView, props: { mode: 'signup' } },
  { path: '/join', name: 'Join', component: AuthView, props: { mode: 'join' } },
  { path: '/team', redirect: '/workspace/team' },
  {
    path: '/process/:projectId',
    name: 'Process',
    component: Process,
    props: true
  },
  {
    path: '/simulation/:simulationId',
    name: 'Simulation',
    component: SimulationView,
    props: true
  },
  {
    path: '/simulation/:simulationId/start',
    name: 'SimulationRun',
    component: SimulationRunView,
    props: true
  },
  {
    path: '/report/:reportId',
    name: 'Report',
    component: ReportView,
    props: true
  },
  {
    path: '/interaction/:reportId',
    name: 'Interaction',
    component: InteractionView,
    props: true
  },
  // An old bookmark or a mistyped address should land in the workspace shell
  // with a way back, not on an empty page.
  { path: '/:pathMatch(.*)*', name: 'NotFound', component: Workspace }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

// Sign-in rules (router/guard.js, unit tested): local mode hides the sign-in pages, team mode sends a signed-out
// person to sign-in with a way back, and a session that ends without a navigation does the same.
installAuthGuard(router, { ready: accountReady, account, sessionEnded, watch, startLocation: START_LOCATION })

export default router
