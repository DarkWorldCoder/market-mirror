// Pure helpers for the Connections page and the Models settings: status words, tool hints, form checks and the
// model cards. No network calls here, so they are tested in node (src/workspace/__tests__/connections.test.js).

/** A saved MCP server's state as a dot colour and a plain label. */
export function connectorStatus(connector) {
  const status = connector?.status
  if (status === 'connected') return { tone: 'ok', label: 'Connected' }
  if (status === 'expired') return { tone: 'error', label: 'Sign-in expired' }
  if (status === 'auth_required') {
    return connector?.auth?.type === 'oauth' && !connector?.auth?.signed_in ? { tone: 'info', label: 'Needs sign-in' } : { tone: 'error', label: 'Not accepted' }
  }
  if (status === 'error') return { tone: 'error', label: 'Error' }
  return { tone: 'idle', label: 'Not checked' }
}

/** What a tool says it does, from the hints its server declares. Only read-only tools can run in chat. */
export function toolHint(tool) {
  if (tool?.read_only) return { id: 'read', label: 'Read-only', usable: true }
  if (tool?.destructive) return { id: 'destructive', label: 'Can change or delete data', usable: false }
  if (tool?.open_world) return { id: 'writes', label: 'Acts outside this app', usable: false }
  return { id: 'writes', label: 'May change data', usable: false }
}

const MCP_TRANSPORT = 'Streamable HTTP'
export function transportLabel() { return MCP_TRANSPORT }

/** Field errors for the Add MCP server form, in plain words. Empty object when the draft can be checked. */
export function validateServerDraft(draft = {}) {
  const errors = {}
  const name = String(draft.name || '').trim()
  const url = String(draft.url || '').trim()
  if (!name) errors.name = 'Give the server a name you will recognise.'
  else if (name.length > 100) errors.name = 'Use 100 characters or fewer.'
  if (!url) errors.url = 'Paste the server address.'
  else {
    let parsed = null
    try { parsed = new URL(url) } catch { errors.url = 'This does not look like a web address. It should start with https://' }
    if (parsed) {
      const host = parsed.hostname.toLowerCase()
      if (parsed.protocol !== 'https:') errors.url = 'Use an address that starts with https://'
      else if (parsed.username || parsed.password) errors.url = 'Remove the user name or password from the address. Put a token in the token field instead.'
      else if (parsed.search || parsed.hash) errors.url = 'Remove the part after ? or # from the address.'
      else if (host === 'localhost' || host.endsWith('.localhost') || /^127\./.test(host) || host === '[::1]' || /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host)) {
        errors.url = 'Servers on this computer or a private network cannot be added here. Use a public https address.'
      }
    }
  }
  if (String(draft.token || '').length > 8192) errors.token = 'This token is too long.'
  return errors
}

/** "just now", "5 min ago", "3 h ago", or a date. `seconds` is a Unix time in seconds. */
export function relativeTime(seconds, now = Date.now()) {
  if (!seconds) return ''
  const diff = Math.max(0, Math.round(now / 1000 - Number(seconds)))
  if (diff < 45) return 'just now'
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`
  if (diff < 86400) return `${Math.round(diff / 3600)} h ago`
  return new Date(Number(seconds) * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

/** Counts for the Settings > Connections summary and the page header. */
export function connectionsSummary(connectors = [], models = []) {
  const servers = connectors.length
  const connected = connectors.filter(c => c.status === 'connected').length
  const failing = connectors.filter(c => c.status === 'error' || c.status === 'auth_required').length
  const toolsOn = connectors.filter(c => c.enabled).reduce((sum, c) => sum + (c.tools || []).filter(t => t.read_only && (c.allowed_tools || []).includes(t.name)).length, 0)
  const modelsReady = models.filter(m => m.available && m.status !== 'key_rejected').length
  return { servers, connected, failing, toolsOn, modelsReady }
}

// ---- models --------------------------------------------------------------------------------------------------

export const MODEL_STATUS = {
  connected: { label: 'Connected', tone: 'ok' },
  in_use: { label: 'In use', tone: 'ok' },
  configured: { label: 'Key saved', tone: 'info' },
  connect_on_first_use: { label: 'Connects on first use', tone: 'info' },
  key_rejected: { label: 'Key rejected', tone: 'error' },
  needs_connection: { label: 'Not set up', tone: 'idle' },
  not_set_up: { label: 'Not set up', tone: 'idle' },
  no_key_needed: { label: 'No key needed', tone: 'idle' }
}
export function modelStatus(status) { return MODEL_STATUS[status] || MODEL_STATUS.not_set_up }

const LOGIN_LABELS = { claude: 'Claude Code login', codex: 'Codex login', antigravity: 'Antigravity login', gemini: 'Gemini CLI login' }
const LOGIN_HELP = {
  claude: 'Uses the Claude account you are signed in to on this computer. No API key.',
  codex: 'Uses your ChatGPT account through the Codex app on this computer. No API key.',
  antigravity: 'Uses Gemini models through your Antigravity sign-in on this computer. No API key.',
  gemini: 'Uses your Gemini CLI sign-in on this computer. No API key.'
}
const API_HELP = {
  claude: 'Claude models with your Anthropic API key.',
  openai: 'GPT models with your OpenAI API key.',
  gemini: 'Gemini models with your Google AI Studio key.',
  openrouter: 'Many model makers behind one key.',
  ollama: 'Free models running on your own computer with Ollama.',
  custom: 'Any server that speaks the OpenAI format, with its address and model name.'
}
const PROMINENT = ['claude', 'openai', 'gemini', 'openrouter', 'ollama', 'custom']
const RANK = { key_rejected: 0, connected: 1, in_use: 1, connect_on_first_use: 2, configured: 3, needs_connection: 4, not_set_up: 5, no_key_needed: 5 }

function bestStatus(statuses) {
  const order = ['connected', 'connect_on_first_use', 'configured', 'key_rejected', 'needs_connection']
  return order.find(s => statuses.includes(s)) || 'needs_connection'
}

/**
 * One card per way of reaching models: signed-in apps on this computer, then API providers.
 * `settings` is GET /api/workspace/settings `llm`; `catalog` is GET /api/workspace/models `models`;
 * `tested` maps provider id to a check result from this session.
 */
export function modelCards(settings = {}, catalog = [], tested = {}) {
  const gateway = settings.gateway || ''
  const logins = new Map()
  for (const entry of catalog) {
    const backend = entry.connection_backend
    if (!backend) continue
    const card = logins.get(backend) || { id: `login:${backend}`, kind: 'login', backend, name: LOGIN_LABELS[backend] || `${backend} login`, help: LOGIN_HELP[backend] || 'Uses a sign-in on this computer. No API key.', statuses: [], models: [] }
    card.statuses.push(entry.status)
    card.models.push(entry.model)
    logins.set(backend, card)
  }
  const loginCards = [...logins.values()].map(card => {
    const status = bestStatus(card.statuses)
    return { id: card.id, kind: 'login', backend: card.backend, name: card.name, help: card.help, icon: card.backend,
      status, inUse: gateway === card.backend, models: [...new Set(card.models)] }
  })
  const apiCards = (settings.providers || []).map(p => {
    const entries = catalog.filter(m => !m.connection_backend && m.provider === p.id)
    let status = p.key_configured ? 'configured' : ['ollama', 'custom'].includes(p.id) ? 'not_set_up' : 'not_set_up'
    if (entries.some(m => m.status === 'key_rejected')) status = 'key_rejected'
    else if (p.id === 'ollama' && entries.some(m => m.available)) status = 'connected'
    const check = tested[p.id]
    if (check?.status === 'connected') status = 'connected'
    else if (check?.status === 'key_rejected') status = 'key_rejected'
    return { id: `api:${p.id}`, kind: 'api', provider: p.id, name: p.id === 'custom' ? 'Your own model server' : p.label,
      help: API_HELP[p.id] || `${p.label} models with your API key.`, icon: p.id, status,
      inUse: !gateway && settings.provider === p.id, model: p.model, base_url: p.base_url, key_configured: !!p.key_configured,
      keyOptional: ['ollama', 'custom'].includes(p.id), prominent: PROMINENT.includes(p.id) }
  })
  const sortApi = (a, b) => Number(b.inUse) - Number(a.inUse) || (RANK[a.status] ?? 9) - (RANK[b.status] ?? 9) || Number(b.prominent) - Number(a.prominent)
  return { logins: loginCards.sort((a, b) => Number(b.inUse) - Number(a.inUse) || (RANK[a.status] ?? 9) - (RANK[b.status] ?? 9)), apis: apiCards.sort(sortApi) }
}

/** Which API cards to show before "Show all providers": the one in use, anything set up, and the common ones. */
export function visibleApiCards(cards, showAll) {
  if (showAll) return cards
  return cards.filter(card => card.inUse || card.status !== 'not_set_up' || card.prominent)
}

/** The sentence at the top of the Models tab. */
export function inUseLine(settings = {}, cards = { logins: [], apis: [] }) {
  const login = cards.logins.find(c => c.inUse)
  if (login) return `New chats use your ${login.name}${settings.model ? ` (${settings.model})` : ''}.`
  const api = cards.apis.find(c => c.inUse)
  if (api) return `New chats use ${api.name}${settings.model ? ` (${settings.model})` : ''}.`
  return 'No default model is set yet. Pick one below.'
}

/** The address the server uses for a provider today: the active address for the provider in use, else its own saved one. */
export function providerAddress(card = {}, llm = {}) {
  return String((card.inUse ? llm.base_url || card.base_url : card.base_url) || '')
}

/** Whether a key check tested the saved setup (no typed key, the saved address), so its result may change the card's badge. */
export function checkMatchesSaved(body = {}, card = {}, llm = {}) {
  if (body.api_key) return false
  const strip = value => String(value || '').trim().replace(/\/+$/, '')
  return !body.base_url || strip(body.base_url) === strip(providerAddress(card, llm))
}

export const SAVED_TOKEN_MESSAGE = 'Enter the token again, or remove it, to save a different address. The saved token is only sent to the saved address.'

/** Refuse saving a new address while keeping the saved token: that token is only sent to the address it was saved for. */
export function tokenMoveError({ editing = false, savedToken = false, savedUrl = '', url = '', token = '', clearToken = false } = {}) {
  if (!editing || !savedToken || token || clearToken) return ''
  return String(url).trim() === String(savedUrl).trim() ? '' : SAVED_TOKEN_MESSAGE
}

// ---- MCP sign-in, presets and custom headers ----------------------------------------------------------------

/**
 * Quick-start servers. Each URL and sign-in method comes from the vendor's own documentation (`docs`), checked
 * 2026-12-04. `auth`: 'oauth' (a sign-in page; the client is registered automatically), 'oauth_client' (a sign-in
 * page with a client ID you register with the vendor), 'self_hosted' (no hosted server; run the vendor's server).
 */
export const MCP_PRESETS = [
  // https://developers.facebook.com/documentation/ads-commerce/ads-ai-connectors/ads-mcp-server/ads-mcp-server-get-started
  // Facebook Login with your Meta app ID as the client ID, or a user / system-user access token
  // (ads_mcp_management plus ads_read or ads_management).
  { id: 'meta', name: 'Meta Ads', brand: 'meta', provider: 'Facebook', url: 'https://mcp.facebook.com/ads', auth: 'oauth_client', tokenOk: true,
    docs: 'https://developers.facebook.com/documentation/ads-commerce/ads-ai-connectors/ads-mcp-server/ads-mcp-server-get-started',
    tip: 'Sign in with Facebook using your Meta app ID as the client ID, or paste an access token with ads_read.' },
  // https://developers.google.com/analytics/devguides/MCP : a server you run (pipx run analytics-mcp); Google hosts no remote endpoint.
  { id: 'ga', name: 'Google Analytics', brand: 'googleanalytics', provider: 'Google', url: '', auth: 'self_hosted',
    docs: 'https://developers.google.com/analytics/devguides/MCP',
    tip: 'Google publishes this server as a program you run yourself. Put it behind your own https address and paste that address.' },
  // https://developers.hubspot.com/docs/apps/developer-platform/build-apps/create-a-custom-mcp-connector : OAuth with PKCE, your app's client
  { id: 'hubspot', name: 'HubSpot', brand: 'hubspot', provider: 'HubSpot', url: 'https://mcp.hubspot.com', auth: 'oauth_client',
    docs: 'https://developers.hubspot.com/docs/apps/developer-platform/build-apps/create-a-custom-mcp-connector',
    tip: 'HubSpot signs you in through an app you create in HubSpot. Paste its client ID and secret.' },
  // https://developers.klaviyo.com/en/docs/connect_to_the_klaviyo_mcp_server : OAuth with dynamic client registration
  { id: 'klaviyo', name: 'Klaviyo', brand: 'klaviyo', provider: 'Klaviyo', url: 'https://mcp.klaviyo.com/mcp', auth: 'oauth',
    docs: 'https://developers.klaviyo.com/en/docs/connect_to_the_klaviyo_mcp_server', tip: 'Sign in with an Owner, Admin or Manager account.' },
  // https://posthog.com/docs/model-context-protocol/faq : OAuth, or a personal API key made with the MCP Server preset
  { id: 'posthog', name: 'PostHog', brand: 'posthog', provider: 'PostHog', url: 'https://mcp.posthog.com/mcp', auth: 'oauth', tokenOk: true,
    docs: 'https://posthog.com/docs/model-context-protocol/faq', tip: 'Sign in with PostHog, or paste a personal API key made with the MCP Server preset.' },
  // https://docs.stripe.com/mcp : OAuth, or an agent API key as a bearer token
  { id: 'stripe', name: 'Stripe', brand: 'stripe', provider: 'Stripe', url: 'https://mcp.stripe.com', auth: 'oauth', tokenOk: true,
    docs: 'https://docs.stripe.com/mcp', tip: 'Sign in with Stripe, or paste an agent API key.' },
  // https://developers.notion.com/guides/mcp/get-started-with-mcp : OAuth
  { id: 'notion', name: 'Notion', brand: 'notion', provider: 'Notion', url: 'https://mcp.notion.com/mcp', auth: 'oauth',
    docs: 'https://developers.notion.com/guides/mcp/get-started-with-mcp', tip: 'Sign in with Notion and choose the pages to share.' },
  // https://linear.app/docs/mcp : OAuth 2.1 with dynamic client registration, or an API key as a bearer token
  { id: 'linear', name: 'Linear', brand: 'linear', provider: 'Linear', url: 'https://mcp.linear.app/mcp', auth: 'oauth', tokenOk: true,
    docs: 'https://linear.app/docs/mcp', tip: 'Sign in with Linear, or paste an API key.' }
]

export function presetByName(name) { return MCP_PRESETS.find(p => p.name === name || p.id === name) || null }
/** The preset that describes this address: the chosen chip while its address is untouched, else one matching the URL. */
export function activePresetFor(chosen, url) {
  const preset = presetByName(chosen)
  const value = String(url || '').trim().replace(/\/+$/, '')
  if (preset && (!value || (preset.url && preset.url === value) || (preset.auth === 'self_hosted' && !presetForUrl(value)))) return preset
  return presetForUrl(value)
}

export function presetForUrl(url) {
  const value = String(url || '').trim().replace(/\/+$/, '')
  return value ? MCP_PRESETS.find(p => p.url && p.url === value) || null : null
}

/**
 * How the server wants you to sign in: from the last check, else the saved connector, else the preset.
 * Returns { type: 'oauth' | 'bearer' | 'none' | 'unknown', provider, usable, needsClientId, redirectUri, signedIn, account, error }.
 */
export function authNeed({ test = null, connector = null, preset = null } = {}) {
  const detected = test?.auth || connector?.auth?.detected || null
  // The server names the provider from the verified sign-in service (a fixed list, else its domain); a preset's
  // fixed name is used only before anything was checked. Never the MCP server's own words.
  const provider = (name) => name || preset?.provider || preset?.name || 'the provider'
  if (detected?.type === 'oauth' && test?.status !== 'connected') {
    return { type: 'oauth', provider: provider(detected.provider), issuerHost: detected.issuer_host || '', usable: detected.usable !== false, error: detected.error || '',
      needsClientId: detected.registration === 'manual', redirectUri: detected.redirect_uri || '', signedIn: false, account: '' }
  }
  if (test?.status === 'connected') {
    return { type: test.auth?.type || 'none', provider: provider(test.auth?.provider), signedIn: !!test.auth?.signed_in, account: test.auth?.account || '' }
  }
  if (detected?.type === 'bearer') return { type: 'bearer' }
  if (connector?.auth?.type === 'oauth') {
    return { type: 'oauth', provider: provider(connector.auth.provider), issuerHost: connector.auth.issuer_host || '', usable: true,
      needsClientId: !!connector.auth.client_id_configured,
      signedIn: !!connector.auth.signed_in && connector.status !== 'expired', account: connector.auth.account || '', redirectUri: '' }
  }
  if (connector?.token_configured) return { type: 'bearer' }
  if (preset?.auth === 'oauth' || preset?.auth === 'oauth_client') {
    return { type: 'oauth', provider: provider(), usable: true, needsClientId: preset.auth === 'oauth_client', expected: true, signedIn: false, redirectUri: '' }
  }
  return { type: 'unknown' }
}

export function signInLabel(provider = '') {
  const name = String(provider || '').trim()
  return name && name !== 'the provider' ? `Sign in with ${name}` : 'Sign in'
}

/**
 * The dialog's one primary action. `state`: { test, need, busy, clientId, token, useToken, valid }.
 * Returns { action: 'signin' | 'save', label, disabled }.
 */
export function primaryAction(state = {}) {
  const { test = null, need = { type: 'unknown' }, busy = '', clientId = '', token = '', useToken = false, valid = true } = state
  const blocked = !!busy || !valid
  if (need.type === 'oauth' && need.signedIn) return { action: 'save', label: 'Save', disabled: blocked }
  if (need.type === 'oauth' && !useToken && !token) {
    const missing = need.needsClientId && !String(clientId).trim()
    return { action: 'signin', label: signInLabel(need.provider), disabled: blocked || need.usable === false || missing }
  }
  if (!test) return { action: 'save', label: 'Save', disabled: true }
  return { action: 'save', label: test.status === 'connected' ? 'Save' : 'Save anyway', disabled: blocked }
}

/**
 * The question before a pasted client ID is sent to a sign-in service (from oauth/start's `trust_required`).
 * The host is the server's punycode form, so look-alike letters show as xn--.
 */
export function trustPrompt(trust = {}) {
  // The whole issuer (host and path): one host can serve many tenants, so the host alone can look unchanged.
  const where = String(trust.issuer_display || trust.issuer_host || 'this sign-in service')
  const host = String(trust.issuer_host || where)
  if (trust.reason === 'client_issuer_changed') {
    const before = trust.previous_display ? String(trust.previous_display) : ''
    const body = trust.same_host && before
      ? `This server now sends sign-in to ${where} instead of ${before}: the same host, but a different path, which can be a different account or tenant. Your client ID and secret go there only if you trust it.`
      : `This server now sends sign-in to ${where}${before ? ` instead of ${before}` : ''}. Your client ID and secret go there only if you trust it.`
    return { title: 'The sign-in service changed', body, confirm: `Trust ${where}?`, host, where }
  }
  return { title: 'Trust this sign-in service?', body: `Signing in sends your client ID and secret to ${where}.`, confirm: `Trust ${where}?`, host, where }
}

/** One line under a saved server: who is signed in, or what to do next (`action` is a button label). */
export function authLine(connector = {}) {
  const auth = connector.auth || {}
  if (auth.type === 'oauth') {
    if (connector.status === 'expired') return { text: '', action: 'Reconnect' }   // the badge already says it
    if (auth.signed_in) {
      const text = auth.account ? `Signed in as ${auth.account}` : `Signed in${auth.provider ? ` with ${auth.provider}` : ''}`
      return { text, action: connector.status === 'auth_required' ? 'Reconnect' : '' }   // the server refused the saved sign-in
    }
    return { text: `Not signed in${auth.provider ? ` to ${auth.provider}` : ''}`, action: 'Sign in' }
  }
  if (connector.token_configured) return { text: 'Access token saved', action: '' }
  const headers = connector.header_names || []
  if (headers.length) return { text: `${headers.length} custom ${headers.length === 1 ? 'header' : 'headers'}`, action: '' }
  return { text: '', action: '' }
}

const REFUSED_HEADERS = new Set(['connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'proxy-connection', 'te', 'trailer', 'trailers',
  'transfer-encoding', 'upgrade', 'host', 'content-length', 'content-type', 'accept', 'mcp-session-id', 'mcp-protocol-version', 'cookie', 'expect', 'forwarded'])
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}$/
// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u001f\u007f]/

/** Errors per custom header row (index -> message), the same rules as the server. `saved` names keep their saved value when left blank. */
export function headerErrors(rows = [], saved = []) {
  const errors = {}
  const seen = new Set()
  const keep = new Set(saved.map(n => String(n).toLowerCase()))
  rows.forEach((row, i) => {
    const name = String(row?.name || '').trim()
    const value = String(row?.value || '')
    if (!name && !value) return
    const lower = name.toLowerCase()
    if (!HEADER_NAME.test(name)) errors[i] = 'Use letters, digits and - in the name.'
    else if (REFUSED_HEADERS.has(lower) || lower.startsWith('sec-') || lower.startsWith('proxy-')) errors[i] = `${name} cannot be set here.`
    else if (seen.has(lower)) errors[i] = `${name} is listed twice.`
    else if (CONTROL.test(value)) errors[i] = 'Use a single line.'
    else if (!value && !keep.has(lower)) errors[i] = 'Enter a value.'
    seen.add(lower)
  })
  return errors
}

/** The header rows to send, empty rows dropped. */
export function headersBody(rows = []) {
  return rows.filter(r => String(r?.name || '').trim() || String(r?.value || '')).map(r => ({ name: String(r.name || '').trim(), value: String(r.value || '') }))
}

/** A sign-in result from the callback window. Only our own origin and our message shape count. */
export function oauthMessage(event, origin) {
  const data = event?.data
  if (event && 'origin' in event && event.origin !== origin) return null
  if (!data || data.type !== 'mm-oauth' || typeof data.connector !== 'string' || !['connected', 'failed'].includes(data.status)) return null
  return { connector: data.connector, ok: data.status === 'connected', message: String(data.message || '').slice(0, 300) }
}
