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
  return new Error(detail || `Request failed (${res.status})`)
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
  if (res.status === 403 && (await res.clone().json().catch(() => null))?.code === 'sign-in-not-supported') return undefined
  if (!res.ok) throw await problem(res)
  return res.status === 204 ? (null as T) : ((await res.json()) as T)
}

// ---- signing in (the sign-in screen signs in to PHP, then here with the same password) -------------------------

export type DjangoSignIn = 'ok' | 'code' | 'no'
/** Sign in to Django. 'code' = a second factor is asked: answer it with `djangoCode`. Never throws: PHP stays the way in. */
export async function djangoSignIn(username: string, password: string): Promise<DjangoSignIn> {
  if (!enabled()) return 'no'
  try {
    await raw('GET', '/auth/config') // sets the CSRF cookie
    const res = await raw('POST', '/auth/sessions', { username, password })
    if (res.status === 201) { session = true; return 'ok' }
    return res.status === 202 ? 'code' : 'no'
  } catch { return 'no' }
}
export async function djangoCode(token: string): Promise<boolean> {
  try {
    const res = await raw('POST', '/auth/sessions/two-factor', { token })
    if (res.status === 201) session = true
    return res.status === 201
  } catch { return false }
}
export async function djangoSignOut(): Promise<void> {
  session = null
  try { // keepalive: the page is leaving for the PHP sign-out
    await fetch(BASE + '/auth/sessions/current', { method: 'DELETE', credentials: 'same-origin', keepalive: true, headers: { 'X-CSRFToken': decodeURIComponent(cookie('csrftoken')) } })
  } catch { /* the PHP sign-out goes on */ }
}
