// The support portal's side of the conversation with the server (customers, not agents): /api/v1/portal.
import * as dj from './capiDjango'
export const OST = (window as unknown as { OST: { root: string; page: string; slug?: string } }).OST
export class ApiError extends Error {
  status: number
  errors: Record<string, string>
  constructor(status: number, message: string, errors: Record<string, string> = {}) {
    super(message)
    this.status = status
    this.errors = errors
  }
}

export const resetInfo = (token: string) => dj.resetInfo(token)
export const get = <T,>(route: string, params: Record<string, string | number | undefined> = {}) => dj.get<T>(route, params)
export const post = <T,>(route: string, data: Record<string, unknown>, files: File[] = []) => dj.post<T>(route, data, files)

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
