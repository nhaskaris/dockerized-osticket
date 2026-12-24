import { t } from './i18n'
import { setFormats, type DateFormats } from './when'
import { django, hasSession, live, AuthError as DjangoAuthError } from './django'
import * as dj from './tickets'
import * as ppl from './people'
import * as kb from './kbData'
import * as iss from './issueData'
import * as adm from './adminData'
// Talks to osTicket's scp/app-api.php with the agent's own session cookie.

export type QueueNode = { id: number; name: string; hint: string; private: boolean; children: QueueNode[] }
export type Shell = {
  nav: { id: string; name: string; title: string; href: string; active: boolean }[]
  logo: string
  logoDark: string
  name: string
  firstName: string
  admin: boolean
  audit?: boolean // the Help Desk Audit plugin is on and the agent is an admin
  force?: boolean // the agent must change their password first: only My Profile may be used
  logout: string
  langs?: { code: string; name: string }[] // the languages to choose from (only when there is more than one)
  lang?: string
  canCreate: boolean
  kbManage: boolean
  kbCanned: boolean
  csrf: string
}
export type Column = { id: number; heading: string; kind: string }
export type Row = {
  id: number
  number: string
  subject: string
  source: string
  overdue: boolean
  threads: number
  attachments: number
  locked: boolean
  cells: string[]
}
export type TicketList = {
  queue: { id: number; name: string }
  total: number
  page: number
  pageSize: number
  columns: Column[]
  rows: Row[]
  sorts: { id: string; name: string }[]
  canManage: boolean
}

export const AuthError = DjangoAuthError
export type AuthError = DjangoAuthError

const API = '/scp/app-api.php'

async function get<T>(params: Record<string, string | number | undefined>): Promise<T> {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') q.set(k, String(v))
  const res = await fetch(`${API}?${q}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
  if (res.status === 401) throw new AuthError('Session expired')
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { message?: string; error?: string } | null
    if (res.status === 409 && body?.error === 'upgrade' && !location.hash.startsWith('#/upgrade')) location.hash = '#/upgrade' // an upgrade is pending: only the wizard works
    throw new Error(body?.message || t('Request failed (%s)', res.status))
  }
  return res.json() as Promise<T>
}

export const fetchCounts = async (fresh = false): Promise<Record<string, string>> => {
  const d = await django<{ counts: Record<string, number | null> }>('GET', '/queues/counts' + (fresh ? '?fresh=1' : ''))
  if (d) return Object.fromEntries(Object.entries(d.counts).map(([k, v]) => [k, v === null ? '' : String(v)]))
  return (await get<{ counts: Record<string, string> }>({ r: 'counts', fresh: fresh ? 1 : undefined })).counts
}
let auditOn = false
const TAB_NAMES: Record<string, () => [string, string]> = {
  dashboard: () => [t('Dashboard'), t('Agent Dashboard')], users: () => [t('Users'), t('User Directory')], tasks: () => [t('Tasks'), t('Task Queue')],
  tickets: () => [t('Tickets'), t('Ticket Queue')], kbase: () => [t('Knowledgebase'), t('Knowledgebase')], issues: () => [t('Issues'), t('Issues & System Status')],
}
type DjShell = Pick<Shell, 'logo' | 'name' | 'admin' | 'force'> & { language: string; nav: Shell['nav']; logo_dark: string; first_name: string; languages: Shell['langs']; can_create: boolean; audit: boolean; kb_manage: boolean; kb_canned: boolean; date_formats?: DateFormats }
async function shellData(): Promise<Shell> {
  const d = await django<DjShell>('GET', '/me/shell')
  if (!d) return get<Shell>({ r: 'shell' })
  // the sign-out link and the token of what still runs on PHP come from its own session, while there is one
  const php = await get<Shell>({ r: 'shell' }).catch(() => null)
  setFormats(d.date_formats)
  return {
    nav: d.nav.map((n) => { const [name, title] = TAB_NAMES[n.id]?.() ?? [n.name, n.title]; return { ...n, name, title, active: n.id === 'tickets' } }),
    logo: d.logo, logoDark: d.logo_dark, name: d.name, firstName: d.first_name, admin: d.admin, force: d.force, langs: d.languages, lang: d.language,
    canCreate: d.can_create, kbManage: d.kb_manage, kbCanned: d.kb_canned,
    audit: d.audit, logout: php?.logout ?? '', csrf: php?.csrf ?? 'session',
  }
}
export const fetchShell = () => shellData().then((shell) => {
  auditOn = !!shell.audit
  void dj.agentZone()
  return shell
})
export type SavedSearch = { id: number; name: string }
export const fetchQueueData = async () => (await django<{ queues: QueueNode[]; saved: SavedSearch[] }>('GET', '/queues')) ?? get<{ queues: QueueNode[]; saved: SavedSearch[] }>({ r: 'queues' })
export const fetchTickets = async (p: { queue?: number; page?: number; sort?: string; dir?: number; q?: string; adv?: string }): Promise<TicketList> => {
  const q = new URLSearchParams(Object.entries({ queue: p.queue, page: p.page, sort: p.sort, dir: p.dir, q: p.q, adv: p.adv }).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)]))
  return (await dj.table(q)) ?? get<TicketList>({ r: 'tickets', queue: p.queue, p: p.page, sort: p.sort, dir: p.dir, q: p.q, adv: p.adv })
}

/* ---- advanced search ---- */
export type Choice = { id: string; name: string }
export type SearchChoices = { statuses: Choice[]; depts: Choice[]; topics: Choice[]; priorities: Choice[]; sources: Choice[]; agents: Choice[]; teams: Choice[]; periods: Choice[] }
export type Adv = {
  keywords?: string; state?: string; status?: string[]; dept?: string[]; topic?: string[]; priority?: string[]; source?: string[]; agent?: string[]; team?: string[]
  overdue?: string; answered?: string; assigned?: string; created?: string; updated?: string; closed?: string; due?: string
}
type DjangoChoices = Record<'statuses' | 'departments' | 'topics' | 'priorities' | 'sources' | 'agents' | 'teams' | 'periods', { id: number | string; name: string }[]>
export const fetchSearchChoices = async (): Promise<SearchChoices> => {
  const d = await django<DjangoChoices>('GET', '/tickets/search-options')
  if (!d) return get<SearchChoices>({ r: 'searchopts' })
  const pick = (l: DjangoChoices[keyof DjangoChoices]) => l.map((c) => ({ id: String(c.id), name: c.name }))
  return { statuses: pick(d.statuses), depts: pick(d.departments), topics: pick(d.topics), priorities: pick(d.priorities), sources: pick(d.sources), agents: pick(d.agents), teams: pick(d.teams), periods: pick(d.periods) }
}

export type Entry = {
  id: number
  type: 'message' | 'response' | 'note' | 'system' | 'event'
  poster: string
  title: string
  created: string
  edited: boolean
  attachments: number
  files: { name: string; size: number; type: string; url: string }[]
  avatar: string | null
  ts: number
  html: string
  editable?: boolean
}
export type Ticket = {
  audit?: boolean // the Help Desk Audit plugin is on and the agent is an admin
  lock?: { mine: boolean; by: string; seconds: number } | null
  id: number
  number: string
  subject: string
  status: string | null
  state: string | null
  priority: string | null
  department: string | null
  helpTopic: string | null
  source: string
  overdue: boolean
  requester: { name: string | null; email: string }
  assignee: string | null
  created: string
  updated: string
  due: string | null
  thread: Entry[]
  statusId: number | null
  assigneeKey: string
  answered: boolean
  can: { reply: boolean; note: boolean; assign: boolean; close: boolean; status: boolean; transfer: boolean; delete: boolean; edit: boolean; refer?: boolean; answer?: boolean; new_ticket?: boolean; new_task?: boolean }
  csrf: string
}
export type TicketState = Pick<Ticket, 'status' | 'statusId' | 'state' | 'assignee' | 'assigneeKey' | 'updated' | 'overdue' | 'can'>
export type Options = {
  statuses: { id: number; name: string; state: string }[]
  agents: { key: string; name: string }[]
  teams: { key: string; name: string }[]
}
export const fetchOptions = async (id?: number) => (await dj.options(id)) ?? get<Options>({ r: 'options', id })
export type TaskPage = {
  id: number; number: string; title: string; open: boolean; status: string; department: string | null; assignee: string | null
  deptId: number; assigned: boolean; mine: boolean
  created: string; due: string | null; closed: string | null; overdue: boolean; ticket: { id: number; number: string } | null
  thread: Entry[]; can: { reply: boolean; close: boolean; reopen: boolean; assign: boolean; edit: boolean; transfer: boolean; delete: boolean }; csrf: string
}
export const fetchTask = async (id: number) => (await ppl.task(id)) ?? get<TaskPage>({ r: 'task', id })
export const createTask = async (csrf: string, p: { ticket?: number; title: string; description: string; deptId?: number; assignee?: string; duedate?: string; from_entry?: number }) =>
  (await hasSession()) ? ppl.taskCreate(p) : send<{ ok: boolean; id: number }>('taskcreate', csrf, p)
export const postTask = async (csrf: string, p: { id: number; kind: 'reply' | 'note'; text: string; status?: 'open' | 'closed' }) =>
  (await hasSession()) ? ppl.taskPost(p) : (await send<{ task: TaskPage }>('taskpost', csrf, p)).task
export const actTask = async (csrf: string, p: { id: number; action: 'close' | 'reopen' | 'assign' | 'claim' | 'transfer'; assignee?: string; deptId?: number; refer?: boolean; comments?: string }) =>
  (await hasSession()) ? ppl.taskAct(p) : (await send<{ task: TaskPage }>('taskact', csrf, p)).task
export const deleteTask = async (csrf: string, id: number, comments = '') => (await hasSession()) ? ppl.taskDelete(id, comments) : send<{ ok: boolean }>('taskact', csrf, { id, action: 'delete', comments })
export const fetchTaskFields = async (id: number) => (await ppl.taskFields(id)) ?? get<{ groups: { title: string; fields: FieldInfo[] }[] }>({ r: 'taskfields', id })
export const saveTaskFields = async (csrf: string, id: number, values: Record<string, string | string[]>, note: string) =>
  (await hasSession()) ? ppl.taskSetFields(id, values, note) : (await send<{ task: TaskPage }>('taskset', csrf, { id, values, note })).task
export const taskPrintUrl = (id: number, psize = '') => live() ? `/api/v1/tasks/${id}/print${psize ? `?psize=${psize}` : ''}` : `${API}?r=taskprint&id=${id}` + (psize ? `&psize=${psize}` : '')
export const fetchTicket = async (id: number) => (await dj.ticket(id, auditOn)) ?? get<Ticket>({ r: 'ticket', id })

export type PostPayload = {
  id: number
  kind: 'reply' | 'note'
  text: string
  html?: string
  replyTo?: 'all' | 'user' | 'none'
  statusId?: number
  signature?: 'none' | 'mine' | 'dept'
}

export type ReplyOptions = {
  richText: boolean
  canned: { id: number; title: string }[]
  signatures: { mine: string; dept: string }
  defaultSignature: string
}
export const fetchReplyOptions = async (id: number) => (await dj.replyOptions(id)) ?? get<ReplyOptions>({ r: 'replyopts', id })
export const fetchCanned = async (id: number, cid: number) => (await django<{ html: string; text: string }>('GET', `/tickets/${id}/canned-responses/${cid}`)) ?? get<{ html: string; text: string }>({ r: 'canned', id, cid })

// Posting needs the CSRF token the ticket response handed us (same rule as the classic panel).
export async function send<T>(route: string, csrf: string, payload: unknown): Promise<T> {
  const res = await fetch(`${API}?r=${route}`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrf },
    body: JSON.stringify(payload),
  })
  if (res.status === 401) throw new AuthError('Session expired')
  const body = (await res.json().catch(() => null)) as (T & { message?: string }) | null
  if (!res.ok || !body) throw new Error(body?.message || t('Request failed (%s)', res.status))
  return body
}

export const postEntry = async (csrf: string, payload: PostPayload, files: File[] = []): Promise<Entry> => {
  if (await hasSession()) return dj.post(payload, files)
  if (!files.length) return (await send<{ entry: Entry }>('post', csrf, payload)).entry
  // files go as a form: the fields travel as one JSON string
  const form = new FormData()
  form.set('payload', JSON.stringify(payload))
  files.forEach((f) => form.append('files[]', f))
  const res = await fetch(`${API}?r=post`, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'X-CSRFToken': csrf }, body: form })
  if (res.status === 401) throw new AuthError('Session expired')
  const body = (await res.json().catch(() => null)) as { entry?: Entry; message?: string } | null
  if (!res.ok || !body?.entry) throw new Error(body?.message || t('Request failed (%s)', res.status))
  return body.entry
}

export const ticketPrintUrl = (id: number, notes: boolean) =>
  live() ? `/api/v1/tickets/${id}/print?events=1${notes ? '&notes=1' : ''}` : `${API}?r=print&id=${id}${notes ? '&notes=1' : ''}`
export const ticketZipUrl = (id: number) => (live() ? `/api/v1/tickets/${id}/archive?notes=1` : `${API}?r=zip&id=${id}&notes=1`)
export const ticketsExportUrl = (queue: number | undefined, q: string | undefined, adv: string | undefined) => {
  const set = (o: Record<string, string>) => new URLSearchParams(Object.entries(o).filter(([, v]) => v)).toString()
  if (!live()) return `${API}?` + set({ r: 'export', queue: q || adv ? '' : String(queue ?? ''), q: q ?? '', adv: adv ?? '' })
  const search = q ? JSON.stringify({ keywords: q }) : adv ?? ''
  return '/api/v1/tickets/export?' + set({ queue: search ? '' : String(queue ?? ''), adv: search })
}

export const changeTicket = async (csrf: string, id: number, field: 'status' | 'assignee', value: string) =>
  (await hasSession()) ? dj.changeOne(id, field, value) : send<TicketState>('change', csrf, { id, field, value })

export type BulkResult = { ok: boolean; done: number; failed: { id: number; number: string; message: string }[] }
export const bulkChange = async (csrf: string, ids: number[], field: 'status' | 'assignee', value: string) =>
  (await hasSession()) ? dj.changeMany(ids, field, value) : send<BulkResult>('bulk', csrf, { ids, field, value })

export type FieldInfo = {
  key: string; label: string; kind: 'text' | 'memo' | 'bool' | 'choice' | 'date' | 'file' | 'other'
  multi: boolean; choices: { key: string; name: string }[]
  value: string | boolean | string[] | null; display: string; required: boolean; editable: boolean
  held?: { id: number; name: string; url: string }[]
}
export type FieldsData = { head: FieldInfo[]; core: FieldInfo[]; forms: { title: string; fields: FieldInfo[] }[] }
export const fetchFields = async (id: number) => (await dj.fields(id)) ?? get<FieldsData>({ r: 'fields', id })
export const saveField = async (csrf: string, id: number, field: string, value: unknown, comments = '') =>
  (await hasSession()) ? dj.saveField(id, field, value, comments) : send<{ ok: boolean }>('field', csrf, { id, field, value, comments })

export const fetchDepts = async (): Promise<{ id: number; name: string }[]> =>
  (await django<{ results: { id: number; name: string }[] }>('GET', '/departments'))?.results ?? (await get<{ depts: { id: number; name: string }[] }>({ r: 'depts' })).depts
export type ActPayload = { id: number; action: 'transfer' | 'answered' | 'unanswered' | 'delete'; deptId?: number; comments?: string; refer?: boolean }
type Acted = Partial<TicketState> & { department?: string | null; deleted?: boolean }
export const actOnTicket = async (csrf: string, p: ActPayload): Promise<Acted> => {
  if (!(await hasSession())) return send<Acted>('act', csrf, p)
  if (p.action === 'transfer') return dj.transfer(p.id, p.deptId ?? 0, p.comments ?? '', !!p.refer)
  if (p.action !== 'delete') return dj.answered(p.id, p.action === 'answered')
  await django('DELETE', `/tickets/${p.id}`)
  return { deleted: true }
}

// the list and the counts listen for this to refresh after a change made on the ticket page
export const announceChange = () => window.dispatchEvent(new Event('st-changed'))

export type CreateOptions = {
  topics: { id: number; name: string }[]
  priorities: { id: number; name: string }[]
  sources: { key: string; name: string }[]
  depts: { id: number; name: string }[]
  defaults: { topicId: number; priority: number; source: string }
  richText: boolean
  canAssign: boolean
  csrf: string
}
export const fetchCreateOptions = async () => (await dj.createOptions()) ?? get<CreateOptions>({ r: 'createopts' })
export type TicketRow = { id: number; number: string; subject: string; user: string; type: string }
export type Relations = {
  collaborators: { id: number; name: string; email: string; active: boolean }[]
  family: { type: string | null; parent: TicketRow | null; children: TicketRow[] }
  tasks: { id: number; number: string; title: string; open: boolean; assignee: string | null; due: string | null }[]
  banned: boolean
  can: { edit: boolean; merge: boolean; link: boolean; ban: boolean; overdue: boolean; task: boolean }
}
export const fetchRelations = async (id: number) => (await dj.relations(id)) ?? get<Relations>({ r: 'relations', id })
export type PeopleOp = 'owner' | 'addcc' | 'delcc' | 'ban' | 'unban' | 'overdue'
export const changePeople = async (csrf: string, id: number, op: PeopleOp, extra: { userId?: number; collabId?: number } = {}) =>
  (await hasSession()) ? dj.people(id, op, extra) : send<{ ticket: TicketState } & Relations>('people', csrf, { id, op, ...extra })
export const mergeTickets = async (csrf: string, id: number, mode: 'combine' | 'separate' | 'link' | 'unlink', numbers: string[] = [], participants = false) =>
  (await hasSession()) ? dj.merge(id, mode, numbers, participants) : send<Relations>('merge', csrf, { id, mode, numbers, participants })

export const findUsers = async (q: string): Promise<{ id: number; name: string; email: string }[]> =>
  (await django<{ results: { id: number; name: string; email: string }[] }>('GET', '/users/lookup?q=' + encodeURIComponent(q)))?.results ??
  (await get<{ users: { id: number; name: string; email: string }[] }>({ r: 'users', q })).users
export type CreatePayload = {
  uid?: number; email: string; name: string; topicId: number; deptId?: number; priority: number; source: string
  subject: string; text: string; html?: string; assignee?: string; notify: boolean; note?: string
  duedate?: string; fields?: Record<string, unknown>; from_entry?: number
}
export type EntrySeed = {
  format: 'html' | 'text'; body: string; text: string; user: { id: number; name: string; email: string } | null
  files: { id: number; name: string; size: number }[]
}
export const fetchEntrySeed = async (id: number) => (await hasSession()) ? dj.entrySeed(id) : undefined
export const createTicket = async (csrf: string, payload: CreatePayload, files: File[] = []): Promise<{ id: number; number: string }> => {
  if (await hasSession()) return dj.create(payload, files)
  if (!files.length) return send<{ id: number; number: string }>('create', csrf, payload)
  const form = new FormData()
  form.set('payload', JSON.stringify(payload))
  files.forEach((f) => form.append('files[]', f))
  const res = await fetch(`${API}?r=create`, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'X-CSRFToken': csrf }, body: form })
  if (res.status === 401) throw new AuthError('Session expired')
  const body = (await res.json().catch(() => null)) as { id?: number; number?: string; message?: string } | null
  if (!res.ok || body?.id === undefined) throw new Error(body?.message || t('Request failed (%s)', res.status))
  return { id: body.id, number: body.number ?? '' }
}
export const fetchTopicForm = async (id: number) => (await dj.topicForm(id)) ?? (await get<{ groups: { title: string; fields: FieldInfo[] }[] }>({ r: 'topicform', id })).groups

/* ---- user directory ---- */
export type UserRow = { id: number; name: string; email: string; status: string; locked: boolean; registered: boolean; tickets: number; created: string; updated: string }
export type UserList = {
  rows: UserRow[]; total: number; page: number; pageSize: number; sort: string; dir: 'asc' | 'desc'; csrf: string
  can: { create: boolean; edit: boolean; manage: boolean; delete: boolean; registration: boolean }
}
export const fetchUsers = async (p: { q?: string; page?: number; sort?: string; dir?: string }) =>
  (await ppl.userList(p)) ?? get<UserList>({ r: 'userlist', q: p.q, p: p.page, sort: p.sort, dir: p.dir })
export const hasAudit = () => auditOn
export const auditExportUrl = (params: Record<string, string>) =>
  live() ? `/api/v1/audits/export?${new URLSearchParams(params)}` : `${API}?${new URLSearchParams({ r: 'adminauditexport', ...params })}`
// forms of a record (Django only)
export type RecordKind = 'tickets' | 'users' | 'organizations'
export type RecordFormsData = { forms: { id: number; title: string; removable: boolean }[]; available: { id: number; title: string }[] }
export const canManageForms = () => live()
export const fetchForms = async (kind: RecordKind, id: number) => (await django<RecordFormsData>('GET', `/${kind}/${id}/forms`))!
export const saveForms = (kind: RecordKind, id: number, forms: number[]) => django('PUT', `/${kind}/${id}/forms`, { forms })

// every ticket of a user or an organization, open and closed (Django only)
export const ownerExportUrl = (kind: 'user' | 'org', id: number) => (live() ? `/api/v1/tickets/export?${kind}=${id}` : '')
export const usersExportUrl = (q: string) => live() ? `/api/v1/users/export${q ? '?q=' + encodeURIComponent(q) : ''}` : `${API}?r=userlist&export=1${q ? '&q=' + encodeURIComponent(q) : ''}`
export type UserAction = 'lock' | 'unlock' | 'reset' | 'register' | 'setorg' | 'delete'
export const userAction = async (csrf: string, action: UserAction, ids: number[], extra: { orgId?: number; deleteTickets?: boolean } = {}) =>
  (await hasSession()) ? ppl.userAct(action, ids, extra) : send<{ ok: boolean; done: number; failed: number }>('useract', csrf, { action, ids, ...extra })
export const fetchOrgs = async () => (await ppl.orgNames()) ?? (await get<{ orgs: { id: number; name: string }[] }>({ r: 'orgs' })).orgs
export const addUser = async (csrf: string, u: { name: string; email: string; phone?: string; notes?: string }) =>
  (await hasSession()) ? ppl.userAdd(u) : send<{ ok: boolean; id: number; name: string }>('useradd', csrf, u)
export type DirectoryPeople = { available: boolean; results: { name: string; email: string; exists: boolean }[] }
export const searchDirectory = async (q: string) => (await hasSession())
  ? django<DirectoryPeople>('GET', `/users/directory?q=${encodeURIComponent(q)}`) : undefined
export const importFromDirectory = (email: string) => django<{ id: number }>('POST', '/users/directory', { email })
export const importUsers = async (csrf: string, pasted: string, file?: File | null): Promise<number> => {
  if (await hasSession()) return ppl.userImport(pasted, file)
  if (!file) return (await send<{ count: number }>('userimport', csrf, { pasted })).count
  const form = new FormData()
  form.set('payload', JSON.stringify({ pasted }))
  form.set('import', file)
  const res = await fetch(`${API}?r=userimport`, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'X-CSRFToken': csrf }, body: form })
  if (res.status === 401) throw new AuthError('Session expired')
  const body = (await res.json().catch(() => null)) as { count?: number; message?: string } | null
  if (!res.ok || body?.count === undefined) throw new Error(body?.message || t('Request failed (%s)', res.status))
  return body.count
}

/* ---- one user ---- */
export type UserAccountInfo = { username: string; confirmed: boolean; locked: boolean; pwreset: boolean; forbidPw: boolean }
export type UserPageData = {
  audit?: boolean
  id: number; name: string; email: string; org: { id: number; name: string } | null; status: string; avatar: string | null
  created: string; updated: string; groups: { title: string; fields: FieldInfo[] }[]; account: UserAccountInfo | null
  tickets: { id: number; number: string; subject: string; status: string; state: string; department: string; created: string; updated: string }[]
  notes: { id: number; poster: string; body: string; when: string }[]
  can: { create: boolean; edit: boolean; manage: boolean; delete: boolean; registration: boolean; note: boolean }
  csrf: string
}
export const fetchUser = async (id: number) => (await ppl.user(id)) ?? get<UserPageData>({ r: 'user', id })
export const saveUser = async (csrf: string, id: number, values: Record<string, unknown>) => (await hasSession()) ? ppl.userSave(id, values) : send<UserPageData>('userset', csrf, { id, values })
export type AccountOp = { op: 'register' | 'reset' | 'activation' } | { op: 'update'; username: string; password: string; locked: boolean; pwreset: boolean; forbidPw: boolean }
export const userAccount = async (csrf: string, id: number, o: AccountOp) => (await hasSession()) ? ppl.userAccount(id, o) : send<UserPageData>('useraccount', csrf, { id, ...o })
export const setUserOrg = async (csrf: string, id: number, orgId: number) => (await hasSession()) ? ppl.userSetOrg(id, orgId) : send<UserPageData>('userorg', csrf, { id, orgId })
export const addUserNote = async (csrf: string, id: number, note: string) => (await hasSession()) ? ppl.userNote(id, note) : send<UserPageData>('usernote', csrf, { id, note })

/* ---- organizations ---- */
export type OrgRow = { id: number; name: string; users: number; created: string; updated: string }
export type OrgPerms = { create: boolean; edit: boolean; delete: boolean; addUser: boolean }
export type OrgList = { rows: OrgRow[]; total: number; page: number; pageSize: number; sort: string; dir: 'asc' | 'desc'; can: OrgPerms; csrf: string }
export const fetchOrgList = async (p: { q?: string; page?: number; sort?: string; dir?: string }) =>
  (await ppl.orgList(p)) ?? get<OrgList>({ r: 'orglist', q: p.q, p: p.page, sort: p.sort, dir: p.dir })
export const fetchOrgForm = async () => (await ppl.orgForm()) ?? get<{ groups: { title: string; fields: FieldInfo[] }[] }>({ r: 'orgnew' })
export const addOrg = async (csrf: string, values: Record<string, unknown>) => (await hasSession()) ? ppl.orgAdd(values) : send<{ ok: boolean; id: number }>('orgadd', csrf, { values })
export const deleteOrgs = async (csrf: string, ids: number[]) => (await hasSession()) ? ppl.orgDelete(ids) : send<{ ok: boolean; done: number; failed: number }>('orgact', csrf, { action: 'delete', ids })
export type OrgPageData = {
  id: number; name: string; manager: string; managerKey: string; domain: string
  collabAll: boolean; collabPrimary: boolean; assignManager: boolean; sharing: '' | 'sharing-primary' | 'sharing-all'
  created: string; updated: string; groups: { title: string; fields: FieldInfo[] }[]
  members: { id: number; name: string; email: string; primary: boolean }[]
  tickets: { id: number; number: string; subject: string; status: string; department: string; created: string; updated: string; user: string }[]
  notes: { id: number; poster: string; body: string; when: string }[]
  agents: { key: string; name: string }[]; teams: { key: string; name: string }[]
  can: OrgPerms; csrf: string
}
export const fetchOrg = async (id: number) => (await ppl.org(id)) ?? get<OrgPageData>({ r: 'org', id })
export type OrgSettings = { values: Record<string, unknown>; domain: string; manager: string; collabAll: boolean; collabPrimary: boolean; assignManager: boolean; sharing: string; contacts: number[] }
export const saveOrg = async (csrf: string, id: number, s: OrgSettings) => (await hasSession()) ? ppl.orgSave(id, s) : send<OrgPageData>('orgset', csrf, { id, ...s })
export const orgUsers = async (csrf: string, id: number, o: { op: 'add'; userId: number } | { op: 'remove'; userIds: number[] }) => (await hasSession()) ? ppl.orgMembers(id, o) : send<OrgPageData>('orgusers', csrf, { id, ...o })
export const addOrgNote = async (csrf: string, id: number, note: string) => (await hasSession()) ? ppl.orgNote(id, note) : send<OrgPageData>('orgnote', csrf, { id, note })

export const saveSearch = async (csrf: string, name: string, adv: Adv): Promise<{ ok: boolean; id: number }> => {
  const d = await django<{ id: number }>('POST', '/saved-searches', { name, adv })
  return d ? { ok: true, id: d.id } : send<{ ok: boolean; id: number }>('savesearch', csrf, { name, adv })
}
export const deleteSearch = async (csrf: string, id: number): Promise<{ ok: boolean }> =>
  (await django<null>('DELETE', '/saved-searches/' + id)) === undefined ? send<{ ok: boolean }>('delsearch', csrf, { id }) : { ok: true }

/* ---- the task list ---- */
export type TaskRow = {
  id: number; number: string; title: string; open: boolean; overdue: boolean; department: string; assignee: string | null
  ticket: { id: number; number: string } | null; created: string; updated: string; due: string | null; closed: string | null
}
export type TaskList = {
  rows: TaskRow[]; total: number; page: number; pageSize: number; queue: string; q: string; sort: string; dir: 'asc' | 'desc'
  stats: { open: number; assigned: number; overdue: number; closed: number }; can: { delete: boolean; assign: boolean; transfer: boolean; create: boolean }; csrf: string
}
export const fetchTaskList = async (p: { queue?: string; q?: string; page?: number; sort?: string; dir?: string }) =>
  (await ppl.taskList(p)) ?? get<TaskList>({ r: 'tasklist', queue: p.queue, q: p.q, p: p.page, sort: p.sort, dir: p.dir })
export const taskListExportUrl = (queue: string, q: string, sort: string, dir: string) =>
  live() ? ppl.taskExportUrl(queue, q, sort, dir) : `${API}?` + new URLSearchParams({ r: 'tasklist', export: '1', queue, sort, dir, ...(q ? { q } : {}) }).toString()
export const actTaskBulk = async (csrf: string, p: { action: 'assign' | 'delete' | 'transfer'; ids: number[]; assignee?: string; deptId?: number }) =>
  (await hasSession()) ? ppl.taskBulk(p) : send<{ ok: boolean; done: number; failed: number }>('taskbulk', csrf, p)

/* ---- knowledge base ---- */
export type KbCategory = { id: number; name: string; fullName: string; type: string; public: number; faqs: number; updated: string; parent: number; description?: string; children?: KbCategory[]; top?: { id: number; question: string }[] }
export type KbFaqRow = { id: number; question: string; visibility: string; published: boolean; attachments: boolean; updated: string; excerpt?: string; category: { id: number; name: string } | null }
export type KbData = {
  mode: 'home' | 'category' | 'search'; can: { manage: boolean }; csrf: string
  filters: { total: number; categories: { id: number; name: string; count: number }[]; topics: { id: number; name: string; count: number }[] }
  categories?: KbCategory[]; category?: KbCategory; faqs?: KbFaqRow[]; recent?: KbFaqRow[]
}
export const fetchKb = async (p: { cid?: number; q?: string; topic?: number }) =>
  (await kb.home(p)) ?? get<KbData>({ r: 'kb', cid: p.cid, q: p.q, topic: p.topic })
export type FaqPage = {
  id: number; question: string; html: string; category: { id: number; name: string; public: boolean } | null; visibility: string; ispublished: number; published: boolean
  updated: string; attachments: { id: number; fileId: number; name: string; size: number; url: string }[]; topics: { id: number; name: string }[]; can: { manage: boolean }; csrf: string
}
export const fetchFaq = async (id: number) =>
  (await kb.faq(id)) ?? get<FaqPage>({ r: 'faq', id })
export const faqPrintUrl = (id: number) => live() ? `/api/v1/kb/faqs/${id}/print` : `${API}?r=faqprint&id=${id}`
export type Langs = { primary: string; others: { code: string; name: string }[] }
export type FileKeep = { fileId: number; name: string; size: number }
export type FaqForm = {
  categories: { id: number; name: string }[]; topics: { id: number; name: string }[]; langs: Langs
  values: { trans: Record<string, { question: string; answer: string }>; id: number; question: string; answer: string; notes: string; category_id: number; ispublished: number; topics: number[]; files: FileKeep[] } | null
}
export const fetchFaqForm = async (id?: number) =>
  (await kb.faqForm(id)) ?? get<FaqForm>({ r: 'faqform', id })
// a form with files: the fields travel as one JSON string, the files as files[]
async function sendForm<T>(route: string, csrf: string, payload: unknown, files: File[]): Promise<T> {
  const form = new FormData()
  form.set('payload', JSON.stringify(payload))
  files.forEach((f) => form.append('files[]', f))
  const res = await fetch(`${API}?r=${route}`, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'X-CSRFToken': csrf }, body: form })
  if (res.status === 401) throw new AuthError('Session expired')
  const body = (await res.json().catch(() => null)) as (T & { message?: string }) | null
  if (!res.ok || !body) throw new Error(body?.message || t('Request failed (%s)', res.status))
  return body
}
export const saveFaq = async (csrf: string, p: { id?: number; question: string; answer: string; notes: string; category_id: number; ispublished: number; topics: number[]; keep: number[]; trans: Record<string, { question: string; answer: string }> }, files: File[]) =>
  (await hasSession()) ? kb.saveFaq(p, files) : sendForm<{ ok: boolean; id: number }>('faqsave', csrf, p, files)
export const faqAct = async (csrf: string, id: number, action: 'publish' | 'unpublish' | 'delete') =>
  (await hasSession()) ? kb.faqAct(id, action) : send<{ ok: boolean; deleted?: boolean; category?: number; faq?: FaqPage }>('faqact', csrf, { id, action })
export type CatRow = KbCategory
export const fetchCats = async (p: { sort?: string; dir?: string }) =>
  (await kb.categories(p)) ?? get<{ rows: CatRow[]; sort: string; dir: 'asc' | 'desc'; csrf: string }>({ r: 'catlist', sort: p.sort, dir: p.dir })
export type CatForm = { parents: { id: number; name: string }[]; langs: Langs; values: { trans: Record<string, { name: string; description: string }>; id: number; name: string; ispublic: number; pid: number; description: string; notes: string } | null }
export const fetchCat = async (id?: number) =>
  (await kb.categoryForm(id)) ?? get<CatForm>({ r: 'cat', id })
export const saveCat = async (csrf: string, p: { id?: number; name: string; ispublic: number; pid: number; description: string; notes: string; trans: Record<string, { name: string; description: string }> }) =>
  (await hasSession()) ? kb.saveCategory(p) : send<{ ok: boolean; id: number }>('catsave', csrf, p)
export const catAct = async (csrf: string, action: 'public' | 'private' | 'delete', ids: number[]) =>
  (await hasSession()) ? kb.categoriesAct(action, ids) : send<{ ok: boolean; done: number; failed: number }>('catact', csrf, { action, ids })
export type CannedRow = { id: number; title: string; enabled: boolean; department: string; files: number; updated: string }
export const fetchCannedList = async (p: { sort?: string; dir?: string }) =>
  (await kb.cannedList(p)) ?? get<{ rows: CannedRow[]; sort: string; dir: 'asc' | 'desc'; csrf: string }>({ r: 'cannedlist', sort: p.sort, dir: p.dir })
export type CannedForm = { depts: { id: number; name: string }[]; values: { id: number; title: string; response: string; notes: string; isenabled: number; dept_id: number; files: FileKeep[] } | null }
export const fetchCannedForm = async (id?: number) =>
  (await kb.cannedForm(id)) ?? get<CannedForm>({ r: 'cannedget', id })
export const saveCanned = async (csrf: string, p: { id?: number; title: string; response: string; notes: string; isenabled: number; dept_id: number; keep: number[] }, files: File[]) =>
  (await hasSession()) ? kb.saveCanned(p, files) : sendForm<{ ok: boolean; id: number }>('cannedsave', csrf, p, files)
export const cannedAct = async (csrf: string, action: 'enable' | 'disable' | 'delete', ids: number[]) =>
  (await hasSession()) ? kb.cannedAct(action, ids) : send<{ ok: boolean; done: number; failed: number }>('cannedact', csrf, { action, ids })

/* ---- dashboard ---- */
export type DashMetrics = { created: number; closed: number; sla_total: number; sla: number | null; resp: number | null; reopen: number | null }
export type Dash = {
  start: string; period: string; periods: { value: string; label: string }[]; range: number; span: string
  kpis: { key: string; label: string; total: number; last: number; values: number[] }[]
  groups: { key: string; label: string; columns: string[]; rows: string[][] }[]
  plot: { times: number[]; series: Record<string, number[]> }
  cur: DashMetrics; prev: DashMetrics
  statuses: { name: string; state: string; n: number }[]
  weekday: [string, number][]
  sources: { name: string; n: number }[]
  agents: { name: string; open: number; closed: number; replies: number; resp: number | null }[]
}
export const fetchDashboard = async (p: { start?: string; period?: string; range?: number }): Promise<Dash> => {
  const q = new URLSearchParams(Object.entries({ start: p.start, period: p.period, range: p.range }).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)]))
  return (await django<Dash>('GET', '/dashboard?' + q)) ?? get<Dash>({ r: 'dashboard', start: p.start || undefined, period: p.period, range: p.range })
}
export const dashExportUrl = (group: string, start: string, period: string) =>
  live() ? `/api/v1/dashboard/export?group=${encodeURIComponent(group)}&start=${encodeURIComponent(start)}&period=${encodeURIComponent(period)}`
    : `${API}?r=dashexport&group=${encodeURIComponent(group)}&start=${encodeURIComponent(start)}&period=${encodeURIComponent(period)}`

/* ---- agent directory and my profile ---- */
export type DirRow = { id: number; name: string; dept: string; email: string; phone: string; ext: string; mobile: string }
export type DirPage = { rows: DirRow[]; total: number; page: number; pageSize: number; q: string; did: number; sort: string; dir: 'asc' | 'desc'; depts: { id: number; name: string }[] }
export const fetchDirectory = async (p: { q?: string; did?: number; sort?: string; dir?: string; page?: number }): Promise<DirPage> => {
  const q = new URLSearchParams(Object.entries({ q: p.q, dept: p.did || '', sort: p.sort, dir: p.dir, page: p.page }).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)]))
  const d = await django<{ count: number; results: { id: number; name: string; department: string; email: string; phone: string; ext: string; mobile: string }[]; departments?: { id: number; name: string }[] }>('GET', '/directory/agents?' + q)
  if (!d) return get<DirPage>({ r: 'directory', q: p.q || undefined, did: p.did || undefined, sort: p.sort, dir: p.dir, p: p.page })
  return {
    rows: d.results.map((a) => ({ id: a.id, name: a.name, dept: a.department, email: a.email, phone: a.phone, ext: a.ext, mobile: a.mobile })),
    total: d.count, page: p.page ?? 1, pageSize: 25, q: p.q ?? '', did: p.did ?? 0, sort: p.sort ?? 'name', dir: p.dir === 'desc' ? 'desc' : 'asc', depts: d.departments ?? [],
  }
}
export type ProfileValues = {
  id: number; firstname: string; lastname: string; email: string; phone: string; phone_ext: string; mobile: string; username: string; backend: string; passwd: boolean
  onvacation: boolean; signature: string; avatar: string; avatarChangeable: boolean; max_page_size: number; auto_refresh_rate: number; default_from_name: string
  default_ticket_queue_id: number; thread_view_order: string; default_signature_type: string; default_paper_size: string; reply_redirect: string; img_att_view: string
  editor_spacing: string; timezone: string; datetime_format: string; lang: string; locale: string
}
export type Profile = {
  values: ProfileValues; queues: { id: number; name: string }[]; langs: { code: string; name: string }[]; locales: { code: string; name: string }[]
  papers: { value: string; label: string }[]; zones: { value: string; label: string }[]; systemPageSize: number; hideStaffName: boolean; forcePasswd: boolean; notice: string; csrf: string
}
type DjProfile = {
  id: number; username: string; firstname: string; lastname: string; email: string; phone: string; phone_ext: string; mobile: string; signature: string
  on_vacation: boolean; avatar: { url: string; changeable: boolean }; page_size: number; auto_refresh_rate: number; default_from_name: string; default_queue: number | null
  thread_order: string; default_signature: string; paper_size: string; reply_redirect: string; image_attachments: string; editor_spacing: string
  timezone: string; datetime_format: string; language: string; locale: string; can_change_password: boolean; must_change_password: boolean
}
type DjOptions = { queues: { id: number; name: string }[]; languages: { code: string; name: string }[]; paper_sizes: string[]; timezones: string[]; system_page_size: number; locales: { code: string; name: string }[]; hide_staff_name: boolean }
const profileValues = (d: DjProfile): ProfileValues => ({
  id: d.id, firstname: d.firstname, lastname: d.lastname, email: d.email, phone: d.phone, phone_ext: d.phone_ext, mobile: d.mobile, username: d.username,
  backend: d.can_change_password ? 'local' : 'external', passwd: d.can_change_password, onvacation: d.on_vacation, signature: d.signature, avatar: d.avatar.url,
  avatarChangeable: d.avatar.changeable, max_page_size: d.page_size, auto_refresh_rate: d.auto_refresh_rate, default_from_name: d.default_from_name,
  default_ticket_queue_id: d.default_queue ?? 0, thread_view_order: d.thread_order, default_signature_type: d.default_signature, default_paper_size: d.paper_size,
  reply_redirect: d.reply_redirect, img_att_view: d.image_attachments, editor_spacing: d.editor_spacing, timezone: d.timezone, datetime_format: d.datetime_format,
  lang: d.language, locale: d.locale,
})
// the names of the PHP profile values -> the names of PATCH /me/profile
const PROFILE_KEYS: Record<string, string> = {
  onvacation: 'on_vacation', max_page_size: 'page_size', default_ticket_queue_id: 'default_queue', thread_view_order: 'thread_order', default_signature_type: 'default_signature',
  default_paper_size: 'paper_size', img_att_view: 'image_attachments', lang: 'language',
}
export const fetchProfile = async (): Promise<Profile> => {
  const d = await django<DjProfile & { options: DjOptions }>('GET', '/me/profile')
  if (!d) return get<Profile>({ r: 'profile' })
  const o = d.options
  let notice = ''
  if (d.must_change_password) notice = t('Hi %s - You must change your password to continue!', d.firstname)
  else if (d.on_vacation) notice = t("Welcome back %s! You are listed as 'on vacation'. Please let your manager know that you are back.", d.firstname)
  return {
    values: profileValues(d), queues: o.queues, langs: o.languages, locales: o.locales,
    papers: o.paper_sizes.map((v) => ({ value: v, label: t(v) })), zones: o.timezones.map((v) => ({ value: v, label: v.replaceAll('/', ' / ') })),
    systemPageSize: o.system_page_size, hideStaffName: o.hide_staff_name, forcePasswd: d.must_change_password, notice, csrf: 'session',
  }
}
export const saveProfile = async (csrf: string, p: Partial<ProfileValues> & { avatar_code?: string }): Promise<{ ok: boolean; values: ProfileValues }> => {
  if (!live()) return send<{ ok: boolean; values: ProfileValues }>('profilesave', csrf, p)
  const body: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(p)) if (k !== 'avatar_code' && !['id', 'username', 'backend', 'passwd', 'avatar', 'avatarChangeable'].includes(k)) body[PROFILE_KEYS[k] ?? k] = k === 'default_ticket_queue_id' && !v ? null : v
  if (p.signature !== undefined) {
    const sent = await dj.pictures(p.signature)
    body.signature = sent.html
    body.signature_uploads = sent.tokens
  }
  const d = await django<DjProfile>('PATCH', '/me/profile', body)
  return { ok: true, values: profileValues(d!) }
}
export const changePassword = async (csrf: string, p: { current: string; passwd1: string; passwd2: string }): Promise<{ ok: boolean }> => {
  if (!live()) return send<{ ok: boolean }>('profilepasswd', csrf, p)
  if (p.passwd1 !== p.passwd2) throw new Error(t('Passwords do not match'))
  await django<null>('PUT', '/me/password', { current_password: p.current, new_password: p.passwd1 })
  return { ok: true }
}
export const changeAvatar = async (csrf: string): Promise<{ ok: boolean; code: string; avatar: string }> => {
  if (!live()) return send<{ ok: boolean; code: string; avatar: string }>('profileavatar', csrf, {})
  const d = await django<{ url: string }>('PUT', '/me/avatar')
  return { ok: true, code: '', avatar: d!.url }
}

/* ---- issues and system status ---- */
export type IssueOpt = { value: string; label: string }
export type IssueRow = { id: number; title: string; severity: string; severityLabel: string; stage: string; stageLabel: string; services: { id: number; name: string }[]; updated: string }
export type IssueList = {
  overall: 'operational' | 'degraded' | 'outage'; rows: IssueRow[]; services: { id: number; name: string }[]; admin: boolean; severities: IssueOpt[]; stages: IssueOpt[]; csrf: string
  public?: boolean; subscribers?: { confirmed: number; pending: number; addresses: number }; lastMail?: { ok: boolean; time: string; error: string } | null
}
export const fetchIssues = async () =>
  (await iss.list()) ?? get<IssueList>({ r: 'issues' })
export type IssueUpdate = { id: number; staff: string; created: string; stage: string | null; stageLabel: string; public: boolean; body: string; canTouch: boolean }
export type IssueDetail = { issue: IssueRow & { description: string; created: string; by: string; resolved: string }; updates: IssueUpdate[]; admin: boolean; csrf: string }
export const fetchIssue = async (id: number) =>
  (await iss.issue(id)) ?? get<IssueDetail>({ r: 'issue', id })
export const saveIssue = async (csrf: string, p: { id?: number; title: string; description?: string; severity: string; services: number[] }) =>
  (await hasSession()) ? iss.save(p) : send<{ ok: boolean; id: number }>('issuesave', csrf, p)
export const postIssueUpdate = async (csrf: string, p: { id: number; body: string; stage: string; is_public: boolean }) =>
  (await hasSession()) ? iss.update(p) : send<{ ok: boolean }>('issueupdate', csrf, p)
export const editIssueUpdate = async (csrf: string, p: { uid: number; body: string; is_public: boolean }) =>
  (await hasSession()) ? iss.editUpdate(p) : send<{ ok: boolean }>('issueupdateedit', csrf, p)
export const deleteIssueUpdate = async (csrf: string, uid: number) =>
  (await hasSession()) ? iss.deleteUpdate(uid) : send<{ ok: boolean }>('issueupdatedel', csrf, { uid })
export const deleteIssue = async (csrf: string, id: number) =>
  (await hasSession()) ? iss.remove(id) : send<{ ok: boolean }>('issuedelete', csrf, { id })
export const setIssueVisibility = async (csrf: string, pub: boolean) =>
  (await hasSession()) ? iss.visibility(pub) : send<{ ok: boolean; public: boolean }>('issuevis', csrf, { public: pub })
export const issueMailTest = async (csrf: string) =>
  (await hasSession()) ? iss.mailTest() : send<{ ok: boolean; message: string }>('issuenotifytest', csrf, {})
export type SvcRow = {
  id: number; name: string; description: string; state: string; stateLabel: string
  check: { type: string; target: string; expect: string; auto: boolean; ok: boolean | null; msg: string; last: string; autoDown: boolean; beatUrl: string }
}
export type SvcList = { rows: SvcRow[]; admin: boolean; states: IssueOpt[]; checkTypes: IssueOpt[]; csrf: string }
export const fetchIssueServices = async () =>
  (await iss.services()) ?? get<SvcList>({ r: 'issueservices' })
export const issueServiceAct = async (csrf: string, p: Record<string, unknown>) =>
  (await hasSession()) ? iss.serviceAct(p) : send<{ ok: boolean }>('issueservice', csrf, p)

/* ---- admin panel: agents, teams, roles, departments ---- */
export const adminGet = async <T,>(r: string, params: Record<string, string | number | undefined> = {}) =>
  ((await adm.read(r, params)) as T | undefined) ?? get<T>({ r, ...params })
export const adminSendForm = async <T = { ok: boolean; message?: string }>(r: string, csrf: string, payload: unknown, files: File[]) =>
  ((await adm.writeForm(r, payload, files)) as T | undefined) ?? sendForm<T>(r, csrf, payload, files)
export const adminSend = async <T = { ok: boolean; id?: number; message?: string; warn?: string }>(r: string, csrf: string, payload: unknown) =>
  ((await adm.write(r, payload)) as T | undefined) ?? send<T>(r, csrf, payload)
