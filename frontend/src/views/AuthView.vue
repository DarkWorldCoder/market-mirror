<template>
  <!-- Layout from the shadcn-vue login block (centered card on a muted page), with the team-invite accept block's banner.
       The column is anchored near the top, so a message under a field grows the card downward instead of moving it. -->
  <main class="mm-auth text-foreground flex min-h-svh flex-col items-center px-4 pb-10 md:px-10" :data-theme="theme">
    <!-- faint dots and a few meteors behind the card; still under reduced motion, hidden from assistive tech -->
    <div class="mm-auth-decor" aria-hidden="true"><DotPattern :gap="22" /><Meteors :count="8" /></div>
    <div class="mm-auth-column flex w-full max-w-sm flex-col gap-6">
      <a href="/" class="text-foreground flex items-center gap-2 self-center text-sm font-medium no-underline"><MarketMirrorLogo :size="24" />MarketMirror</a>

      <Card>
        <CardHeader class="text-center">
          <h1 data-slot="card-title" class="text-xl leading-tight font-semibold">{{ heading }}</h1>
          <CardDescription>{{ subheading }}</CardDescription>
          <p v-if="route.query.expired === '1'" class="text-muted-foreground text-center text-xs" role="status">Your session ended. Sign in to continue.</p>
        </CardHeader>
        <CardContent class="grid gap-6">
          <div v-if="invite" class="bg-muted/60 flex items-center gap-3 rounded-lg border p-3">
            <Avatar :name="invite.workspace" class="size-10 text-sm" />
            <div class="grid min-w-0 flex-1 gap-0.5 text-sm">
              <span class="truncate font-medium">{{ invite.workspace }}</span>
              <span class="text-muted-foreground truncate text-xs">{{ invite.email || 'Anyone with this link' }} · expires {{ when(invite.expires_at) }}</span>
            </div>
            <Badge variant="secondary">{{ invite.role }}</Badge>
          </div>
          <div v-if="inviteError" class="mm-auth-alert" role="alert"><CircleAlert class="size-4 shrink-0" aria-hidden="true" /><span>{{ inviteError }}</span></div>

          <div v-if="signedIn && invite" class="grid gap-3">
            <p class="text-muted-foreground text-center text-sm">Signed in as {{ account.account.email }}.</p>
            <div v-if="error" class="mm-auth-alert" role="alert"><CircleAlert class="size-4 shrink-0" aria-hidden="true" /><span>{{ error }}</span></div>
            <Button class="w-full" :disabled="busy" @click="join">Join {{ invite.workspace }}</Button>
          </div>

          <form v-else class="grid gap-5" novalidate @submit.prevent="submit">
            <div v-if="screen === 'signup'" class="grid gap-2">
              <Label for="mm-name">Your name <span class="text-muted-foreground font-normal">(optional)</span></Label>
              <Input id="mm-name" v-model.trim="name" autocomplete="name" maxlength="80" placeholder="Sam Rivera" />
            </div>
            <div class="grid gap-2">
              <Label for="mm-email">Email</Label>
              <Input id="mm-email" v-model.trim="email" type="email" autocomplete="email" required maxlength="320" placeholder="you@company.com" :aria-invalid="invalid('email') || undefined" :aria-describedby="describedBy('email')" />
              <p v-if="fieldErrors.email" id="mm-email-err" class="mm-auth-field-error">{{ fieldErrors.email }}</p>
            </div>
            <div class="grid gap-2">
              <Label for="mm-password">Password</Label>
              <Input id="mm-password" v-model="password" type="password" :autocomplete="screen === 'signup' ? 'new-password' : 'current-password'" required minlength="12" maxlength="256" :aria-invalid="invalid('password') || undefined" :aria-describedby="describedBy('password', screen === 'signup' ? 'mm-password-help' : '')" />
              <p v-if="fieldErrors.password" id="mm-password-err" class="mm-auth-field-error">{{ fieldErrors.password }}</p>
              <p v-else-if="screen === 'signup'" id="mm-password-help" class="text-muted-foreground text-xs">At least 12 characters.</p>
            </div>
            <div v-if="screen === 'signup' && !invite && account.bootstrap_required" class="grid gap-2">
              <Label for="mm-bootstrap">Setup code</Label>
              <Input id="mm-bootstrap" v-model.trim="bootstrapCode" type="password" autocomplete="off" required maxlength="200" :aria-invalid="invalid('bootstrap') || undefined" :aria-describedby="describedBy('bootstrap', 'mm-bootstrap-help')" />
              <p v-if="fieldErrors.bootstrap" id="mm-bootstrap-err" class="mm-auth-field-error">{{ fieldErrors.bootstrap }}</p>
              <p id="mm-bootstrap-help" class="text-muted-foreground text-xs">The first account owns this server. Use MM_BOOTSTRAP_TOKEN or the bootstrap.token file named in the server log.</p>
            </div>
            <div v-if="screen === 'signup' && !invite" class="grid gap-2">
              <Label for="mm-workspace">Workspace name <span class="text-muted-foreground font-normal">(optional)</span></Label>
              <Input id="mm-workspace" v-model.trim="workspaceName" maxlength="80" placeholder="Acme marketing" />
            </div>
            <div v-if="error" id="mm-auth-error" class="mm-auth-alert" role="alert"><CircleAlert class="size-4 shrink-0" aria-hidden="true" /><span>{{ error }}</span></div>
            <Button type="submit" class="w-full" :disabled="busy">
              <LoaderCircle v-if="busy" class="animate-spin" aria-hidden="true" />
              {{ screen === 'signup' ? (invite ? 'Create account and join' : 'Create account') : (invite ? 'Sign in and join' : 'Sign in') }}
            </Button>
          </form>

          <div v-if="!signedIn" class="grid gap-3 text-center text-sm">
            <p>
              <template v-if="screen === 'signup'">Already have an account? <button type="button" class="mm-auth-link" @click="switchTo('login')">Sign in</button></template>
              <template v-else-if="signUpAllowed">New here? <button type="button" class="mm-auth-link" @click="switchTo('signup')">Create an account</button></template>
              <template v-else>Sign-ups are unavailable without an invitation.</template>
            </p>
            <p v-if="screen === 'login'">
              <button type="button" class="mm-auth-link" :aria-expanded="showResetHelp" aria-controls="mm-reset-help" @click="showResetHelp = !showResetHelp">Forgot password?</button>
            </p>
            <p v-if="showResetHelp" id="mm-reset-help" class="text-muted-foreground text-xs text-balance" role="status">Password reset by email is not available yet. Ask a workspace owner or whoever runs this server to reset your password.</p>
          </div>
        </CardContent>
      </Card>

      <p class="text-muted-foreground text-center text-xs text-balance">MarketMirror tests ideas on simulated buyers. Its results are simulated directions, not measurements of real people.</p>
    </div>
  </main>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { CircleAlert, LoaderCircle } from 'lucide-vue-next'
import MarketMirrorLogo from '../components/MarketMirrorLogo.vue'
import { DotPattern, Meteors } from '../components/fx'
import { Avatar } from '../components/ui/avatar'
import { Badge } from '../components/ui/badge'
import { Button } from '../components/ui/button'
import { Card, CardContent, CardDescription, CardHeader } from '../components/ui/card'
import { Input } from '../components/ui/input'
import { Label } from '../components/ui/label'
import { account as accountState, acceptInvitation, invitationFromHash, previewInvitation, signedIn, signIn, signUp } from '../workspace/account.js'
import { canSignUp, signupSubheading } from '../workspace/authCopy.js'
import { chooseTheme, storedTheme } from '../workspace/theme.js'

const props = defineProps({ mode: { type: String, default: 'login' } })
const route = useRoute()
const router = useRouter()
const account = computed(() => accountState.value)
const PENDING = 'mm-pending-invite'
const screen = ref(props.mode === 'join' ? 'signup' : props.mode)
const name = ref(''), email = ref(''), password = ref(''), workspaceName = ref(''), bootstrapCode = ref('')
const busy = ref(false), error = ref(''), inviteError = ref('')
// Field messages from the form check, and the fields a server error is about (for aria-invalid).
const fieldErrors = reactive({ email: '', password: '', bootstrap: '' })
const errorFields = ref([])
const token = ref(''), invite = ref(null)
const showResetHelp = ref(false)
const theme = chooseTheme(storedTheme(), window.matchMedia?.('(prefers-color-scheme: dark)').matches)
const when = (iso) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
const heading = computed(() => invite.value ? `Join ${invite.value.workspace}` : screen.value === 'signup' ? 'Create your account' : 'Welcome back')
const signUpAllowed = computed(() => canSignUp(account.value.signups, Boolean(invite.value), Boolean(account.value.first_account)))
const subheading = computed(() => {
  if (invite.value) return screen.value === 'signup' ? 'Create an account to accept this invitation.' : 'Sign in to accept this invitation.'
  if (screen.value === 'login') return 'Sign in with your email and password.'
  if (account.value.first_account) return 'You are the first person here, so you will own the first workspace.'
  return signupSubheading(account.value.signups)
})

const invalid = (field) => Boolean(fieldErrors[field]) || errorFields.value.includes(field)
function describedBy(field, help = '') {
  return [fieldErrors[field] ? `mm-${field}-err` : '', !fieldErrors[field] ? help : '', errorFields.value.includes(field) ? 'mm-auth-error' : ''].filter(Boolean).join(' ') || undefined
}
function clearErrors() { error.value = ''; errorFields.value = []; Object.assign(fieldErrors, { email: '', password: '', bootstrap: '' }) }
function switchTo(next) { screen.value = next; clearErrors() }
// Once a field has a message, it updates as you type, so it clears the moment the value is fine.
watch([email, password, bootstrapCode], () => { if (Object.values(fieldErrors).some(Boolean)) validate(); errorFields.value = [] })

watch(screen, () => { showResetHelp.value = false })
watch(() => props.mode, (mode) => { screen.value = mode === 'join' ? 'signup' : mode; clearErrors() })
onMounted(() => { readInvite(); window.addEventListener('hashchange', readInvite) })
watch(signUpAllowed, (allowed) => { if (!allowed && screen.value === 'signup' && !invite.value) screen.value = 'login' })
onUnmounted(() => window.removeEventListener('hashchange', readInvite))
async function readInvite() {
  inviteError.value = ''
  token.value = invitationFromHash() || (() => { try { return sessionStorage.getItem(PENDING) || '' } catch { return '' } })()
  if (location.hash) history.replaceState(history.state, '', location.pathname + location.search)
  if (!token.value) return
  try {
    sessionStorage.setItem(PENDING, token.value)
    invite.value = await previewInvitation(token.value)
    if (invite.value.email) email.value = invite.value.email
  } catch (err) {
    inviteError.value = err.message; token.value = ''; invite.value = null; sessionStorage.removeItem(PENDING)
  }
}

function done() {
  try { sessionStorage.removeItem(PENDING) } catch { /* nothing pending */ }
  const next = typeof route.query.next === 'string' && route.query.next.startsWith('/') && !route.query.next.startsWith('//') ? route.query.next : '/'
  router.replace(next)
}

function validate() {
  const value = email.value
  fieldErrors.email = !value ? 'Enter your email address.' : /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value) ? '' : 'Enter an email address like you@company.com.'
  fieldErrors.password = !password.value ? 'Enter your password.' : screen.value === 'signup' && password.value.length < 12 ? 'Use at least 12 characters.' : ''
  fieldErrors.bootstrap = screen.value === 'signup' && !invite.value && account.value.bootstrap_required && !bootstrapCode.value ? 'Enter the setup code.' : ''
  return ['email', 'password', 'bootstrap'].filter(field => fieldErrors[field])
}

// Which fields a server answer is about, so they are marked and point at the message.
function fieldsFor(err) {
  if (err?.code === 'bootstrap_required') return ['bootstrap']
  if (screen.value === 'login' && err?.status === 401) return ['email', 'password']
  if (/email/i.test(err?.message || '')) return ['email']
  if (/password/i.test(err?.message || '')) return ['password']
  return []
}

async function join() {
  busy.value = true; error.value = ''
  try { await acceptInvitation(token.value); done() } catch (err) { error.value = err.message } finally { busy.value = false }
}

async function submit() {
  error.value = ''; errorFields.value = []
  const bad = validate()
  if (bad.length) { nextTick(() => document.getElementById(`mm-${bad[0]}`)?.focus()); return }
  busy.value = true
  try {
    if (screen.value === 'signup') {
      await signUp({ email: email.value, password: password.value, name: name.value, ...(token.value ? { invitation: token.value } : { workspace_name: workspaceName.value || undefined, ...(bootstrapCode.value ? { bootstrap_token: bootstrapCode.value } : {}) }) })
    } else {
      await signIn(email.value, password.value)
      if (token.value) await acceptInvitation(token.value)
    }
    password.value = ''; bootstrapCode.value = ''
    done()
  } catch (err) {
    error.value = err.message
    errorFields.value = fieldsFor(err)
  } finally {
    busy.value = false
  }
}
</script>

<style>
/* This page sits outside the workspace shell and its stylesheets, so it carries the shell's colour tokens itself.
   The values match .ws in assets/workspace-theme.css (gold accent on lavender); move them to design-system.css
   when the shared tokens land there. The reset lives in the base layer so the shadcn utility classes still win. */
.mm-auth{--bg:#eef0fb;--panel:#fff;--panel-2:#f4f5fb;--line:#dfe2ef;--text:#242536;--muted:#626579;--accent:#70530d;--accent-2:#fbf2cc;--no:#a94f58;--primary-foreground:#fff;font-family:'Geist',ui-sans-serif,system-ui,sans-serif;-webkit-font-smoothing:antialiased;color:var(--text);background:radial-gradient(ellipse at 0% 0%,#dfe7ff 0%,transparent 48%),radial-gradient(ellipse at 100% 0%,#f2e6f7 0%,transparent 44%),radial-gradient(ellipse at 100% 100%,#e3f4ec 0%,transparent 47%),#f3f3fc}
.mm-auth[data-theme='dark']{--bg:#202335;--panel:#292d42;--panel-2:#30354e;--line:#43465f;--text:#f1eff8;--muted:#b9b9cf;--accent:#f1d77a;--accent-2:#4c432e;--no:#edabb4;--primary-foreground:#2c2940;background:radial-gradient(ellipse at 0% 0%,#303652,transparent 60%),radial-gradient(ellipse at 100% 100%,#29413d,transparent 56%),#212438}
@layer base{.mm-auth *,.mm-auth *::before,.mm-auth *::after{border-color:var(--line)}.mm-auth button,.mm-auth input{appearance:none;background-color:transparent;border:0 solid var(--line);font:inherit;color:inherit;margin:0}.mm-auth button{cursor:pointer}.mm-auth h1,.mm-auth h3,.mm-auth p{margin:0}}
/* The card's top edge stays put: roughly centred on a tall screen, near the top on a short one. */
.mm-auth-column{padding-top:max(24px,calc(50svh - 300px))}
.mm-auth{position:relative;isolation:isolate}.mm-auth-decor{position:absolute;inset:0;z-index:0;overflow:hidden;pointer-events:none}.mm-auth-column{position:relative;z-index:1}
.mm-auth [data-slot='card']{border-color:var(--line);box-shadow:0 2px 5px rgb(57 54 100 / 3%),0 14px 45px rgb(74 72 122 / 6%)}
.mm-auth [data-slot='input']{height:40px;background:var(--panel)}
.mm-auth [data-slot='input'][aria-invalid='true']{border-color:var(--no)}
.mm-auth [data-slot='input']:focus-visible{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 30%,transparent)}
.mm-auth [data-slot='button']{height:40px}
.mm-auth-alert{display:flex;align-items:flex-start;gap:8px;padding:10px 12px;border:1px solid color-mix(in srgb,var(--no) 40%,var(--line));border-radius:8px;background:color-mix(in srgb,var(--no) 8%,var(--panel));color:var(--text);font-size:13px;line-height:1.5}
.mm-auth-alert svg{margin-top:2px;color:var(--no)}
.mm-auth-field-error{color:var(--no);font-size:12px;line-height:1.5}
.mm-auth-link{display:inline;min-height:24px;padding:0;text-decoration:underline;text-underline-offset:4px;color:var(--text)}
.mm-auth-link:hover{color:var(--accent)}
.mm-auth a:focus-visible,.mm-auth-link:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}
@media (pointer:coarse){.mm-auth [data-slot='button'],.mm-auth [data-slot='input']{height:44px}}
</style>
