import type { ChallengeInfo } from './Challenge'
// The Django backend (/api/v1) next to scp/app-api.php. A screen asks `django(...)` first for the routes that are ported
// (see backend/legacy/ported.yaml); without a Django session (an agent who signs in through LDAP/SSO, an email code that
// did not match, a backend that is down) the call returns `undefined` and the caller uses the PHP route as before.
export class AuthError extends Error {}

const BASE = '/api/v1'
const OFF_KEY = 'ost.api' // localStorage 'php' switches the Django calls off in this browser (a way back while both exist)

let session: boolean | null = null // is there a Django session? null = not asked yet
let asking: Promise<boolean> | null = null

const cookie = (name: string) => document.cookie.split('; ').find((c) => c.startsWith(name + '='))?.slice(name.length + 1) ?? ''
export const enabled = () => localStorage.getItem(OFF_KEY) !== 'php'

type Problem = { detail?: string; title?: string; code?: string; errors?: Record<string, string[]> }

async function raw(method: string, path: string, body?: unknown, extra: Record<string, string> = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json', ...extra }
  let payload: BodyInit | undefined
  if (body instanceof FormData) payload = body
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body) }
  if (method !== 'GET') headers['X-CSRFToken'] = decodeURIComponent(cookie('csrftoken'))
  return fetch(BASE + path, { method, credentials: 'same-origin', headers, body: payload, cache: 'no-store' })
}

async function problem(res: Response): Promise<Error> {
  const p = (await res.json().catch(() => null)) as Problem | null
  const detail = p?.detail || (p?.errors && Object.values(p.errors).flat()[0]) || p?.title
  return Object.assign(new Error(detail || `Request failed (${res.status})`), { status: res.status, errors: p?.errors })
}

// the CSRF cookie and whether the agent has a Django session (one GET, remembered; a 401 later forgets it)
export function hasSession(): Promise<boolean> {
  if (!enabled()) return Promise.resolve(false)
  if (session !== null) return Promise.resolve(session)
  asking ??= raw('GET', '/auth/config')
    .then(async (r) => (r.ok ? ((await r.json()) as { signed_in: boolean }).signed_in : false))
    .catch(() => false)
    .then((ok) => (session = ok))
    .finally(() => { asking = null })
  return asking
}
export const live = () => session === true // is there a Django session (known after the first call)
export const forget = () => { session = null }

/** Call a Django route. `undefined` = there is no Django session: use the PHP route. Errors are the server's own message. */
export async function django<T>(method: string, path: string, body?: unknown): Promise<T | undefined> {
  if (!(await hasSession())) return undefined
  const res = await raw(method, path, body)
  if (res.status === 401) { session = false; return undefined }
  if (res.status === 403) {
    const type = String((await res.clone().json().catch(() => null))?.type ?? '')
    // an account Django cannot sign in, or one that must set up two-factor authentication first: PHP serves the screen meanwhile
    if (type.endsWith('/sign-in-not-supported') || type.endsWith('/two-factor-setup-required')) return undefined
  }
  if (!res.ok) throw await problem(res)
  const text = await res.text() // 204, and some 201/202 answers, have no body
  return (text ? JSON.parse(text) : null) as T
}

// ---- signing in (the sign-in screen signs in to PHP, then here with the same password) -------------------------

export type DjangoSignIn = 'ok' | 'code' | { error: string }
/** Sign in to Django. 'code' = a second factor is asked: answer it with `djangoCode`. Never throws: PHP stays the way in. */
export async function djangoSignIn(username: string, password: string, challenge = ''): Promise<DjangoSignIn> {
  if (!enabled()) return { error: '' }
  try {
    await raw('GET', '/auth/config') // sets the CSRF cookie
    const res = await raw('POST', '/auth/sessions', { username, password, challenge })
    if (res.status === 201) { session = true; return 'ok' }
    return res.status === 202 ? 'code' : { error: (await problem(res)).message }
  } catch { return { error: '' } }
}
export async function djangoCode(token: string): Promise<boolean> {
  try {
    const res = await raw('POST', '/auth/sessions/two-factor', { token })
    if (res.status === 201) session = true
    return res.status === 201
  } catch { return false }
}
/** Forgotten password. `false` = the Django backend is not there: use the PHP route. Errors are the server's message. */
async function reset(method: string, path: string, body: unknown): Promise<boolean> {
  if (!enabled()) return false
  const res = await raw('GET', '/auth/config').then(() => raw(method, path, body)).catch(() => null)
  if (!res || res.status === 404 || res.status >= 502) return false
  if (!res.ok) throw await problem(res)
  return true
}
export const djangoResetMail = (username: string, challenge = '') => reset('POST', '/auth/password-resets', { username, challenge })
export const djangoResetPassword = (token: string, username: string, password: string) =>
  reset('PUT', `/auth/password-resets/${encodeURIComponent(token)}`, { username, new_password: password })

/** The single sign-on providers the Django backend offers for agents (empty when it has none or cannot be reached). */
export type SsoProvider = { id: number; name: string; start: string }
export async function djangoProviders(): Promise<SsoProvider[]> {
  if (!enabled()) return []
  try {
    const res = await raw('GET', '/auth/external')
    return res.ok ? ((await res.json()) as { providers?: SsoProvider[] }).providers ?? [] : []
  } catch { return [] }
}
/** The bot checks the enabled plugins ask for, and on which forms. */
export async function djangoChallenges(): Promise<ChallengeInfo[]> {
  if (!enabled()) return []
  try {
    const res = await raw('GET', '/auth/challenges')
    return res.ok ? ((await res.json()) as { challenges?: ChallengeInfo[] }).challenges ?? [] : []
  } catch { return [] }
}

export type SignInScreen = { signed_in: boolean; title: string; banner: string; company: string; allow_reset: boolean; logo: string }
/** What the sign-in screen shows; `null` when the Django backend is not there. */
export async function djangoScreen(): Promise<SignInScreen | null> {
  if (!enabled()) return null
  try {
    const res = await raw('GET', '/auth/config')
    return res.ok ? ((await res.json()) as SignInScreen) : null
  } catch { return null }
}

/** Open a page of the panel. The sign-in screen and the app share one address, so a change of the part after # reloads. */
export function enter(url: string): void {
  const to = new URL(url, location.href)
  if (to.pathname !== location.pathname) { location.href = to.href; return }
  history.replaceState(null, '', to.href)
  location.reload()
}

/** `php` is the classic panel's sign-out link, when it has a session for this agent too. */
export async function signOut(php: string): Promise<void> {
  await djangoSignOut()
  if (php) location.href = php
  else enter('/scp/app/#/login')
}

export async function djangoSignOut(): Promise<void> {
  session = null
  try { // keepalive: the page is leaving for the PHP sign-out
    await fetch(BASE + '/auth/sessions/current', { method: 'DELETE', credentials: 'same-origin', keepalive: true, headers: { 'X-CSRFToken': decodeURIComponent(cookie('csrftoken')) } })
  } catch { /* the PHP sign-out goes on */ }
}

// ---- two-factor authentication of the agent (My Profile) ---------------------------------------------------------

export type TwoFactor = {
  method: 'email' | 'authenticator' | null; enabled: boolean; required: boolean; setup_required: boolean
  methods: { id: 'authenticator' | 'email'; name: string }[]; pending: string | null
}
export type TwoFactorStart = { method: 'email' | 'authenticator'; secret?: string; otpauth_uri?: string; sent_to?: string; expires_in: number }

async function twoFactor<T>(method: string, body?: unknown): Promise<T | undefined> {
  if (!(await hasSession())) return undefined
  const res = await raw(method, '/me/two-factor', body)
  if (!res.ok) throw await problem(res)
  return res.status === 204 ? (null as T) : ((await res.json()) as T)
}
export const twoFactorStatus = () => twoFactor<TwoFactor>('GET').catch(() => undefined)
export const twoFactorStart = (method: 'email' | 'authenticator', password: string) => twoFactor<TwoFactorStart>('POST', { method, password })
export const twoFactorConfirm = (code: string) => twoFactor<TwoFactor>('PUT', { code })
export const twoFactorOff = (password: string) => twoFactor<null>('DELETE', { password })

/** Must the agent change the password before anything else? (a session Django limited to that; PHP has its own rule) */
export async function passwordChangeRequired(): Promise<boolean> {
  try { return (await django<{ password_change_required?: boolean }>('GET', '/me'))?.password_change_required === true } catch { return false }
}
