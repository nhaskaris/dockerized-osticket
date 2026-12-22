// The support portal's side of the conversation with the server (customers, not agents): the Django backend's
// /api/v1/portal, else client-api.php.
import * as dj from './capiDjango'
export const OST = (window as unknown as { OST: { root: string; page: string; slug?: string } }).OST
const API = (OST.root || '/') + 'client-api.php'

export class ApiError extends Error {
  status: number
  errors: Record<string, string>
  constructor(status: number, message: string, errors: Record<string, string> = {}) {
    super(message)
    this.status = status
    this.errors = errors
  }
}

let csrf = ''
export const setCsrf = (t: string) => { csrf = t }

async function send<T>(route: string, init: RequestInit): Promise<T> {
  const res = await fetch(`${API}?r=${route}`, { credentials: 'same-origin', cache: 'no-store', ...init, headers: { Accept: 'application/json', ...(init.headers ?? {}), ...(init.method === 'POST' ? { 'X-CSRFToken': csrf } : {}) } })
  let body: Record<string, unknown> = {}
  try { body = await res.json() } catch { /* not JSON */ }
  if (typeof body.csrf === 'string') csrf = body.csrf
  if (!res.ok) throw new ApiError(res.status, (body.message as string) || res.statusText, (body.errors as Record<string, string>) ?? {})
  return body as T
}

let django: Promise<boolean> | null = null
export const onDjango = () => (django ??= dj.usable(() => send<{ user: unknown }>('session', {}).then((s) => !!s.user, () => false)))

export const resetInfo = async (token: string) => ((await onDjango()) ? dj.resetInfo(token) : { needsPassword: false })

export const get = async <T,>(route: string, params: Record<string, string | number | undefined> = {}): Promise<T> => {
  if (await onDjango()) return dj.get<T>(route, params)
  const q = Object.entries(params).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => `&${k}=${encodeURIComponent(String(v))}`).join('')
  return send<T>(route + q, {})
}

// files travel as multipart: the data as one JSON part, the files next to it
export async function post<T>(route: string, data: Record<string, unknown>, files: File[] = []): Promise<T> {
  if (await onDjango()) return dj.post<T>(route, data, files)
  if (!files.length) return send<T>(route, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
  const form = new FormData()
  form.append('data', JSON.stringify(data))
  for (const f of files) form.append('files[]', f)
  return send<T>(route, { method: 'POST', body: form })
}

export type Choice = { key: string; name: string }
export type FormField = {
  id: string; name: string; label: string; hint: string
  kind: 'text' | 'memo' | 'bool' | 'date' | 'choice' | 'file' | 'message'
  required: boolean; choices: Choice[]; multi: boolean; time: boolean
  value: string | boolean | string[]; error: string; locked?: boolean
}
export type Group = { title: string; fields: FormField[] }
export type Session = {
  offline: boolean; title: string; company: string; logo: string; headerColor: string; footerColor: string; csrf: string
  user: null | { name: string; email: string; guest: boolean; ticketId: number; tickets: number; mustChangePassword: boolean; logout: string }
  lang: string; rtl: boolean; langs: { code: string; name: string }[]
  nav: { kb: boolean; status: boolean; open: boolean }
  registration: string; registrationOpen: boolean; loginRequired: boolean; allowReset: boolean; verifyEmail: boolean; poweredBy: string
}

// ---- where we are: the address decides the screen, as with the classic pages
const listeners = new Set<() => void>()
export const here = () => {
  const root = OST.root || '/'
  const path = location.pathname.startsWith(root) ? location.pathname.slice(root.length) : location.pathname.replace(/^\//, '')
  return { path, q: new URLSearchParams(location.search) }
}
export function go(url: string, replace = false) {
  if (replace) history.replaceState(null, '', url); else history.pushState(null, '', url)
  window.scrollTo(0, 0)
  listeners.forEach((l) => l())
}
export const subscribe = (l: () => void) => { listeners.add(l); window.addEventListener('popstate', l); return () => { listeners.delete(l); window.removeEventListener('popstate', l) } }
export const url = (p: string) => (OST.root || '/') + p
