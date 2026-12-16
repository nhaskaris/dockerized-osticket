// Client of the new Django backend (/api/v1, see backend/docs/rest-api.md): session cookie + CSRF header, errors as
// RFC 9457 problem details.
export class ApiError extends Error {
  status: number
  title: string
  errors: Record<string, string[]>
  constructor(status: number, title: string, detail: string, errors: Record<string, string[]> = {}) {
    super(detail || title)
    this.status = status
    this.title = title
    this.errors = errors
  }
}

const cookie = (name: string) => document.cookie.split('; ').find((c) => c.startsWith(name + '='))?.slice(name.length + 1)

async function ensureCsrf(): Promise<string> {
  let token = cookie('csrftoken')
  if (!token) {
    await fetch('/api/v1/auth/config', { credentials: 'same-origin' })
    token = cookie('csrftoken')
  }
  return token ?? ''
}

export async function api<T = unknown>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'GET') headers['X-CSRFToken'] = await ensureCsrf()
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const res = await fetch('/api/v1' + path, { method, headers, credentials: 'same-origin', cache: 'no-store', signal, body: body === undefined ? undefined : JSON.stringify(body) })
  if (res.status === 204) return undefined as T
  let data: Record<string, unknown> = {}
  try { data = await res.json() } catch { /* not JSON (a proxy error page, for instance) */ }
  if (!res.ok) throw new ApiError(res.status, String(data.title ?? res.statusText), String(data.detail ?? ''), (data.errors as Record<string, string[]>) ?? {})
  return data as T
}

export type Ref = { id: number; name: string }
export type Me = { id: number; username: string; firstname: string; lastname: string; email: string; is_admin: boolean; assigned_only: boolean; departments: Ref[] }
export type Ticket = {
  id: number; number: string; subject: string; source: string; is_overdue: boolean; is_answered: boolean
  status: { id: number; name: string; state: string } | null
  priority: { id: number; name: string; color: string } | null
  department: Ref | null; assignee: Ref | null; team: Ref | null
  user: { id: number; name: string; email: string | null } | null
  due_date: string | null; created: string; updated: string; closed: string | null
}
export type Entry = { id: number; type: 'message' | 'response' | 'note'; poster: string; staff: Ref | null; title: string; body: string; format: string; created: string }
export type TicketDetail = Ticket & { thread: { id: number | null; entries: Entry[] } }
export type Page<T> = { count: number; next: string | null; previous: string | null; results: T[] }
