import test from 'node:test'
import assert from 'node:assert/strict'
import {
  MCP_PRESETS, activePresetFor, authLine, authNeed, trustPrompt, headerErrors, headersBody, oauthMessage, presetByName, presetForUrl, primaryAction, signInLabel
} from '../connections.js'

test('presets: https URLs, a documented sign-in method and the vendor docs for each', () => {
  for (const p of MCP_PRESETS) {
    assert.ok(['oauth', 'oauth_client', 'self_hosted'].includes(p.auth), p.id)
    assert.match(p.docs, /^https:\/\//, p.id)
    if (p.auth !== 'self_hosted') assert.match(p.url, /^https:\/\/[^/?#]+(\/[^?#]*)?$/, p.id)
    else assert.equal(p.url, '', 'a self-hosted preset has no address to guess')
  }
  assert.equal(presetByName('Meta Ads').url, 'https://mcp.facebook.com/ads')
  assert.equal(presetByName('Meta Ads').auth, 'oauth_client')
  assert.equal(presetByName('Google Analytics').auth, 'self_hosted')
  assert.equal(presetForUrl('https://mcp.linear.app/mcp/').id, 'linear')
  assert.equal(presetForUrl(''), null)
})

test('auth need: the last check wins, then the saved connector, then the preset', () => {
  const meta = presetByName('Meta Ads')
  assert.deepEqual(authNeed({ preset: meta }), { type: 'oauth', provider: 'Facebook', usable: true, needsClientId: true, expected: true, signedIn: false, redirectUri: '' })
  const oauthTest = { status: 'auth_required', auth: { type: 'oauth', usable: true, provider: 'Fake Ads', registration: 'dynamic', redirect_uri: 'http://localhost/cb' } }
  const need = authNeed({ test: oauthTest })
  assert.equal(need.type, 'oauth')
  assert.equal(need.provider, 'Fake Ads')
  assert.equal(need.needsClientId, false)
  assert.equal(need.redirectUri, 'http://localhost/cb')
  assert.equal(authNeed({ test: { status: 'auth_required', auth: { type: 'bearer' } } }).type, 'bearer')
  assert.equal(authNeed({ test: { status: 'connected', tools: [], auth: { type: 'none' } } }).type, 'none')
  const signed = authNeed({ connector: { status: 'connected', auth: { type: 'oauth', signed_in: true, account: 'ada@example.com', provider: 'Fake Ads' } } })
  assert.equal(signed.signedIn, true)
  assert.equal(signed.account, 'ada@example.com')
  assert.equal(authNeed({ connector: { status: 'expired', auth: { type: 'oauth', signed_in: true } } }).signedIn, false)
  assert.equal(authNeed({ connector: { token_configured: true, auth: { type: 'bearer' } } }).type, 'bearer')
  assert.equal(authNeed({}).type, 'unknown')
  assert.equal(authNeed({ test: { status: 'auth_required', auth: { type: 'oauth', usable: false, error: 'not https' } } }).usable, false)
})

test('one primary action: sign in when needed, save once tested, disabled until then', () => {
  const oauth = { type: 'oauth', provider: 'Fake Ads', usable: true, needsClientId: false }
  assert.deepEqual(primaryAction({ need: oauth }), { action: 'signin', label: 'Sign in with Fake Ads', disabled: false })
  assert.equal(primaryAction({ need: { ...oauth, needsClientId: true } }).disabled, true, 'a client ID is needed first')
  assert.equal(primaryAction({ need: { ...oauth, needsClientId: true }, clientId: 'app-1' }).disabled, false)
  assert.equal(primaryAction({ need: { ...oauth, usable: false } }).disabled, true)
  assert.equal(primaryAction({ need: oauth, busy: 'signin' }).disabled, true)
  assert.deepEqual(primaryAction({ need: { ...oauth, signedIn: true } }), { action: 'save', label: 'Save', disabled: false })
  assert.deepEqual(primaryAction({ need: { type: 'unknown' } }), { action: 'save', label: 'Save', disabled: true })
  assert.deepEqual(primaryAction({ need: { type: 'none' }, test: { status: 'connected' } }), { action: 'save', label: 'Save', disabled: false })
  assert.deepEqual(primaryAction({ need: { type: 'bearer' }, test: { status: 'auth_required' } }), { action: 'save', label: 'Save anyway', disabled: false })
  assert.equal(primaryAction({ need: oauth, useToken: true }).action, 'save', 'a token instead of sign-in')
  assert.equal(primaryAction({ need: { type: 'none' }, test: { status: 'connected' }, valid: false }).disabled, true)
  assert.equal(signInLabel(''), 'Sign in')
  assert.equal(signInLabel('the provider'), 'Sign in')
})

test('auth line on each saved server', () => {
  assert.deepEqual(authLine({ status: 'connected', auth: { type: 'oauth', signed_in: true, account: 'ada@example.com' } }), { text: 'Signed in as ada@example.com', action: '' })
  assert.deepEqual(authLine({ status: 'expired', auth: { type: 'oauth', signed_in: false } }), { text: '', action: 'Reconnect' })
  assert.deepEqual(authLine({ status: 'auth_required', auth: { type: 'oauth', provider: 'Notion' } }), { text: 'Not signed in to Notion', action: 'Sign in' })
  assert.deepEqual(authLine({ token_configured: true, auth: { type: 'bearer' } }), { text: 'Access token saved', action: '' })
  assert.deepEqual(authLine({ auth: { type: 'none' }, header_names: ['X-Api-Key'] }), { text: '1 custom header', action: '' })
  assert.deepEqual(authLine({ auth: { type: 'none' } }), { text: '', action: '' })
})

test('custom headers: refused names, duplicates, control characters, kept saved values', () => {
  const rows = [{ name: 'X-Api-Key', value: 'a' }, { name: 'Host', value: 'x' }, { name: 'x-api-key', value: 'b' }, { name: 'Bad Name', value: 'v' },
    { name: 'X-Line', value: 'a\r\nHost: evil' }, { name: 'Transfer-Encoding', value: 'chunked' }, { name: 'X-Saved', value: '' }, { name: '', value: '' },
    { name: 'Proxy-Anything', value: '1' }, { name: 'X-New', value: '' }]
  const errors = headerErrors(rows, ['X-Saved'])
  assert.equal(errors[0], undefined)
  assert.match(errors[1], /cannot be set/)
  assert.match(errors[2], /twice/)
  assert.match(errors[3], /letters/)
  assert.match(errors[4], /single line/)
  assert.match(errors[5], /cannot be set/)
  assert.equal(errors[6], undefined, 'a blank saved value is kept')
  assert.equal(errors[7], undefined, 'an empty row is ignored')
  assert.match(errors[8], /cannot be set/)
  assert.match(errors[9], /Enter a value/)
  assert.deepEqual(headersBody([{ name: ' X-A ', value: '1' }, { name: '', value: '' }]), [{ name: 'X-A', value: '1' }])
})

test('sign-in messages: only our origin and our shape', () => {
  const data = { type: 'mm-oauth', connector: 'mcp_0123456789ab', status: 'connected', message: 'Signed in as ada@example.com.' }
  assert.deepEqual(oauthMessage({ origin: 'http://localhost:3000', data }, 'http://localhost:3000'), { connector: data.connector, ok: true, message: data.message })
  assert.equal(oauthMessage({ origin: 'https://evil.example', data }, 'http://localhost:3000'), null)
  assert.equal(oauthMessage({ data: { ...data, type: 'other' } }, 'x'), null)
  assert.equal(oauthMessage({ data: { ...data, status: 'maybe' } }, 'x'), null)
  assert.equal(oauthMessage({ data }, 'http://localhost:3000').ok, true, 'a BroadcastChannel message has no origin to check')
  assert.equal(oauthMessage({ data: { ...data, status: 'failed' } }).ok, false)
})

test('review: the provider and its host come from the server check, not the preset or the MCP server', () => {
  const meta = presetByName('Meta Ads')
  const checked = { status: 'auth_required', auth: { type: 'oauth', usable: true, provider: 'other.example', issuer_host: 'auth.other.example', registration: 'manual', redirect_uri: 'http://localhost/cb/abc' } }
  const need = authNeed({ test: checked, preset: meta })
  assert.equal(need.provider, 'other.example', 'a preset name never covers a different sign-in service')
  assert.equal(need.issuerHost, 'auth.other.example')
  assert.equal(need.redirectUri, 'http://localhost/cb/abc', 'the per-issuer redirect address comes from the server')
  assert.equal(authNeed({ preset: meta }).provider, 'Facebook', 'before any check the preset names its own service')
  assert.equal(authNeed({ connector: { status: 'connected', auth: { type: 'oauth', signed_in: true, provider: 'Linear', issuer_host: 'mcp.linear.app' } } }).issuerHost, 'mcp.linear.app')
})

test('review: a chosen preset only describes its own address', () => {
  assert.equal(activePresetFor('meta', '').id, 'meta')
  assert.equal(activePresetFor('meta', 'https://mcp.facebook.com/ads').id, 'meta')
  assert.equal(activePresetFor('meta', 'https://other.example/mcp'), null, 'edited address: no Facebook label')
  assert.equal(activePresetFor('meta', 'https://mcp.linear.app/mcp').id, 'linear')
  assert.equal(activePresetFor('ga', 'https://my-ga-bridge.example/mcp').id, 'ga', 'self-hosted presets keep their help for your own address')
  assert.equal(activePresetFor('', 'https://mcp.stripe.com/').id, 'stripe')
})

test('recheck: the trust question names the sign-in service host, first use and after a change', () => {
  const first = trustPrompt({ issuer_host: 'auth.fake.example', reason: 'issuer_trust_required' })
  assert.equal(first.title, 'Trust this sign-in service?')
  assert.match(first.body, /auth\.fake\.example/)
  assert.equal(first.confirm, 'Trust auth.fake.example?')
  const changed = trustPrompt({ issuer_host: 'accounts.xn--ggle-55da.com', reason: 'client_issuer_changed' })
  assert.equal(changed.title, 'The sign-in service changed')
  assert.match(changed.body, /accounts\.xn--ggle-55da\.com/, 'look-alike hosts arrive as punycode and are shown as such')
  assert.equal(trustPrompt({}).host, 'this sign-in service')
})

test('recheck: the trust question shows the whole issuer and points out a path change on the same host', () => {
  const first = trustPrompt({ issuer_host: 'login.microsoftonline.com', issuer_display: 'login.microsoftonline.com/tenant-a/v2.0', reason: 'issuer_trust_required' })
  assert.match(first.body, /login\.microsoftonline\.com\/tenant-a\/v2\.0/)
  assert.equal(first.confirm, 'Trust login.microsoftonline.com/tenant-a/v2.0?')
  const switched = trustPrompt({ issuer_host: 'login.microsoftonline.com', issuer_display: 'login.microsoftonline.com/tenant-b/v2.0',
    previous_display: 'login.microsoftonline.com/tenant-a/v2.0', same_host: true, reason: 'client_issuer_changed' })
  assert.match(switched.body, /tenant-b\/v2\.0 instead of login\.microsoftonline\.com\/tenant-a\/v2\.0/)
  assert.match(switched.body, /same host, but a different path/)
  assert.equal(switched.confirm, 'Trust login.microsoftonline.com/tenant-b/v2.0?')
  const moved = trustPrompt({ issuer_host: 'b.example', issuer_display: 'b.example', previous_display: 'a.example', same_host: false, reason: 'client_issuer_changed' })
  assert.doesNotMatch(moved.body, /same host/)
  assert.match(moved.body, /b\.example instead of a\.example/)
})

test('review: a refused saved sign-in offers Reconnect and keeps the account line', () => {
  assert.deepEqual(authLine({ status: 'auth_required', auth: { type: 'oauth', signed_in: true, account: 'ada@example.com' } }), { text: 'Signed in as ada@example.com', action: 'Reconnect' })
  assert.deepEqual(authLine({ status: 'connected', auth: { type: 'oauth', signed_in: true, account: 'ada@example.com' } }), { text: 'Signed in as ada@example.com', action: '' })
})
