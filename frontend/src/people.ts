// Tasks, users and organizations of /api/v1, in the shapes the screens use. Used when there is a Django session.
import { django } from './django'
import { t } from './i18n'
import { moment, when } from './when'
import { agentZone, assignee, entry, field, upload, type DjEntry } from './tickets'
import type { AccountOp, FieldInfo, OrgList, OrgPageData, OrgSettings, TaskList, TaskPage, UserAction, UserList, UserPageData } from './api'

type Named = { id: number; name: string }
type Paged<T> = { count: number; results: T[] }
const PAGE = 25
const query = (o: Record<string, unknown>) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)])).toString()
const order = (sort: string, dir: string) => (dir === 'desc' ? '-' : '') + sort
const groups = (list: { title: string; fields: FieldInfo[] }[]) => list.map((g) => ({ title: g.title, fields: g.fields.map(field) }))

// ---- tasks

type DjRow = {
  id: number; number: string; title: string; open: boolean; overdue: boolean; department: Named | null; assignee: string | null
  ticket: { id: number; number: string } | null; created: string; updated: string; due: string | null; closed: string | null
}
type DjTask = DjRow & { assigned: boolean; mine: boolean; can: TaskPage['can']; thread: { entries: DjEntry[] } }
const TASK_SORTS: Record<string, string> = { dept: 'department' }

export async function taskList(p: { queue?: string; q?: string; page?: number; sort?: string; dir?: string }): Promise<TaskList | undefined> {
  await agentZone()
  const sort = p.sort || 'created'
  const dir = p.dir === 'asc' ? 'asc' : 'desc'
  const d = await django<Paged<DjRow> & { queue: string; stats: TaskList['stats']; can: TaskList['can'] }>('GET', '/tasks?' + query({ queue: p.queue, q: p.q, page: p.page, ordering: order(TASK_SORTS[sort] ?? sort, dir) }))
  return d && {
    rows: d.results.map((r) => ({
      ...r, department: r.department?.name ?? '', created: when(r.created), updated: when(r.updated),
      due: r.due ? when(r.due) : null, closed: r.closed ? when(r.closed) : null,
    })),
    total: d.count, page: p.page ?? 1, pageSize: PAGE, queue: d.queue, q: p.q ?? '', sort, dir, stats: d.stats, can: d.can, csrf: '',
  }
}

export const taskExportUrl = (queue: string, q: string, sort: string, dir: string) =>
  '/api/v1/tasks/export?' + query({ queue, q, ordering: order(TASK_SORTS[sort] ?? sort, dir) })

function taskPage(d: DjTask): TaskPage {
  return {
    id: d.id, number: d.number, title: d.title, open: d.open, status: d.open ? t('Open') : t('Closed'),
    department: d.department?.name ?? null, deptId: d.department?.id ?? 0, assignee: d.assignee, assigned: d.assigned, mine: d.mine,
    created: when(d.created), due: d.due ? when(d.due) : null, closed: d.closed ? when(d.closed) : null, overdue: d.overdue,
    ticket: d.ticket, thread: d.thread.entries.map((e) => entry(0, e, `/api/v1/tasks/${d.id}`)), can: d.can, csrf: '',
  }
}

export async function task(id: number): Promise<TaskPage | undefined> {
  await agentZone()
  const d = await django<DjTask>('GET', `/tasks/${id}`)
  return d && taskPage(d)
}

export async function taskCreate(p: { ticket?: number; title: string; description: string; deptId?: number; assignee?: string; duedate?: string; from_entry?: number }) {
  await agentZone()
  const d = (await django<DjTask>('POST', '/tasks', {
    title: p.title, description: p.description, ticket: p.ticket ?? null, department: p.deptId || null, from_entry: p.from_entry ?? null,
    due: p.duedate ? moment(p.duedate.replace('T', ' ')).toISOString() : null, assignee: p.assignee ? assignee(p.assignee) : null,
  }))!
  return { ok: true, id: d.id }
}

export async function taskPost(p: { id: number; kind: 'reply' | 'note'; text: string; status?: 'open' | 'closed' }, files: File[] = []): Promise<TaskPage> {
  const d = (await django<{ task: DjTask }>('POST', `/tasks/${p.id}/entries`, {
    type: p.kind === 'reply' ? 'response' : 'note', body: p.text, status: p.status ?? null, attachments: await upload(files),
  }))!
  return taskPage(d.task)
}

export async function taskAct(p: { id: number; action: 'close' | 'reopen' | 'assign' | 'claim' | 'transfer'; assignee?: string; deptId?: number; comments?: string }): Promise<TaskPage> {
  const at = `/tasks/${p.id}`
  const comments = p.comments ?? ''
  if (p.action === 'transfer') {
    const before = (await task(p.id))!
    const moved = await django<DjTask | null>('POST', `${at}/transfer`, { department: p.deptId, comments })
    // moved out of this agent's sight: what was there, with nothing left to do on it
    return moved ? taskPage(moved) : { ...before, can: { reply: false, close: false, reopen: false, assign: false, edit: false, transfer: false, delete: false } }
  }
  const change = p.action === 'assign' ? { assignee: assignee(p.assignee ?? '') } : p.action === 'claim' ? { claim: true } : { status: p.action === 'close' ? 'closed' : 'open' }
  return taskPage((await django<DjTask>('PATCH', at, { ...change, comments }))!)
}

export async function taskDelete(id: number, comments: string) {
  await django('DELETE', `/tasks/${id}`, { comments })
  return { ok: true }
}

export async function taskFields(id: number): Promise<{ groups: { title: string; fields: FieldInfo[] }[] } | undefined> {
  const d = await django<{ groups: { title: string; fields: FieldInfo[] }[] }>('GET', `/tasks/${id}/fields`)
  return d && { groups: groups(d.groups) }
}

export async function taskSetFields(id: number, values: Record<string, string | string[]>, note: string): Promise<TaskPage> {
  return taskPage((await django<{ task: DjTask }>('PATCH', `/tasks/${id}/fields`, { values, note }))!.task)
}

export async function taskBulk(p: { action: 'assign' | 'delete' | 'transfer'; ids: number[]; assignee?: string; deptId?: number }) {
  const d = (await django<{ done: number; failed: number }>('POST', '/tasks/bulk', {
    ids: p.ids, action: p.action, ...(p.assignee ? { assignee: assignee(p.assignee) } : {}), ...(p.deptId ? { department: p.deptId } : {}),
  }))!
  return { ok: true, ...d }
}

// ---- users

type DjUserRow = UserList['rows'][number]
const USER_SORTS: Record<string, string> = { create: 'created', update: 'updated' }

export async function userList(p: { q?: string; page?: number; sort?: string; dir?: string }): Promise<UserList | undefined> {
  const sort = p.sort || 'name'
  const dir = p.dir === 'desc' ? 'desc' : 'asc'
  const d = await django<Paged<DjUserRow> & { can: UserList['can'] }>('GET', '/users?' + query({ q: p.q, page: p.page, ordering: order(USER_SORTS[sort] ?? sort, dir) }))
  return d && { rows: d.results, total: d.count, page: p.page ?? 1, pageSize: PAGE, sort, dir, can: d.can, csrf: '' }
}

type DjNote = { id: number; poster: string; body: string; created: string }
const notes = (list: DjNote[]) => list.map((n) => ({ id: n.id, poster: n.poster, body: n.body, when: n.created }))
type DjUser = Omit<UserPageData, 'org' | 'account' | 'notes' | 'can' | 'csrf' | 'avatar'> & {
  organization: Named | null
  account: { username: string; confirmed: boolean; locked: boolean; password_reset: boolean; password_change_forbidden: boolean } | null
  notes: DjNote[]
  can: Omit<UserPageData['can'], 'note'>
}

function userPage(d: DjUser): UserPageData {
  const a = d.account
  return {
    ...d, org: d.organization, avatar: null, groups: groups(d.groups), notes: notes(d.notes), csrf: '',
    account: a && { username: a.username, confirmed: a.confirmed, locked: a.locked, pwreset: a.password_reset, forbidPw: a.password_change_forbidden },
    can: { ...d.can, note: d.can.edit },
  }
}

export async function user(id: number): Promise<UserPageData | undefined> {
  const d = await django<DjUser>('GET', `/users/${id}`)
  return d && userPage(d)
}
const userNow = async (id: number) => (await user(id))!

export async function userSave(id: number, values: Record<string, unknown>) {
  return userPage((await django<DjUser>('PATCH', `/users/${id}`, { values }))!)
}

export async function userAccount(id: number, o: AccountOp): Promise<UserPageData> {
  const at = `/users/${id}`
  if (o.op === 'register') await django('POST', `${at}/account`)
  else if (o.op === 'reset') await django('POST', `${at}/password-reset`)
  else if (o.op === 'activation') await django('POST', `${at}/activation`)
  else if (o.op === 'update') await django('PUT', `${at}/account`, { username: o.username, password: o.password, locked: o.locked, password_reset: o.pwreset, password_change_forbidden: o.forbidPw })
  return userNow(id)
}

export async function userSetOrg(id: number, orgId: number) {
  await django('PUT', `/users/${id}/organization`, { organization: orgId || null })
  return userNow(id)
}

export async function userNote(id: number, note: string) {
  await django('POST', `/users/${id}/notes`, { note })
  return userNow(id)
}

export async function userAct(action: UserAction, ids: number[], extra: { orgId?: number; deleteTickets?: boolean }) {
  let done = 0
  let why: unknown
  for (const id of ids) {
    const at = `/users/${id}`
    try {
      if (action === 'lock' || action === 'unlock') await django('PATCH', `${at}/account`, { locked: action === 'lock' })
      else if (action === 'reset') await django('POST', `${at}/password-reset`)
      else if (action === 'register') await django('POST', `${at}/account`)
      else if (action === 'setorg') await django('PUT', `${at}/organization`, { organization: extra.orgId })
      else await django('DELETE', at, { delete_tickets: !!extra.deleteTickets })
      done++
    } catch (e) { why = e }
  }
  if (!done) throw why
  return { ok: true, done, failed: ids.length - done }
}

export async function userAdd(u: { name: string; email: string; phone?: string; notes?: string }) {
  const values = Object.fromEntries(Object.entries({ phone: u.phone, notes: u.notes }).filter(([, v]) => v))
  const d = (await django<{ id: number; name: string }>('POST', '/users', { name: u.name, email: u.email, values }))!
  return { ok: true, id: d.id, name: d.name }
}

export async function userImport(pasted: string, file?: File | null): Promise<number> {
  let body: unknown = { text: pasted }
  if (file) { const form = new FormData(); form.set('file', file); body = form }
  return (await django<{ imported: number }>('POST', '/users/import', body))!.imported
}

export const orgNames = async () => (await django<{ results: Named[] }>('GET', '/organizations/lookup'))?.results

// ---- organizations

const ORG_SORTS: Record<string, string> = { create: 'created', update: 'updated' }
type DjOrgCan = { create: boolean; edit: boolean; delete: boolean; add_user: boolean }
const orgCan = (c: DjOrgCan) => ({ create: c.create, edit: c.edit, delete: c.delete, addUser: c.add_user })

export async function orgList(p: { q?: string; page?: number; sort?: string; dir?: string }): Promise<OrgList | undefined> {
  const sort = p.sort || 'name'
  const dir = p.dir === 'desc' ? 'desc' : 'asc'
  const d = await django<Paged<OrgList['rows'][number]> & { can: DjOrgCan }>('GET', '/organizations?' + query({ q: p.q, page: p.page, ordering: order(ORG_SORTS[sort] ?? sort, dir) }))
  return d && { rows: d.results, total: d.count, page: p.page ?? 1, pageSize: PAGE, sort, dir, can: orgCan(d.can), csrf: '' }
}

type DjOrg = {
  id: number; name: string; domain: string; manager: string; manager_name: string; collaborate_all: boolean; collaborate_primary: boolean
  assign_manager: boolean; sharing: '' | 'primary' | 'all'; created: string; updated: string; groups: OrgPageData['groups']
  members: OrgPageData['members']; tickets: OrgPageData['tickets']; notes: DjNote[]; can: DjOrgCan
}

async function orgPage(d: DjOrg): Promise<OrgPageData> {
  const who = (await django<{ agents: Named[]; teams: Named[] }>('GET', '/tickets/search-options'))!
  return {
    id: d.id, name: d.name, manager: d.manager_name, managerKey: d.manager, domain: d.domain, collabAll: d.collaborate_all,
    collabPrimary: d.collaborate_primary, assignManager: d.assign_manager, sharing: d.sharing ? `sharing-${d.sharing}` : '',
    created: d.created, updated: d.updated, groups: groups(d.groups), members: d.members, tickets: d.tickets, notes: notes(d.notes),
    agents: who.agents.map((a) => ({ key: `s${a.id}`, name: a.name })), teams: who.teams.map((a) => ({ key: `t${a.id}`, name: a.name })),
    can: orgCan(d.can), csrf: '',
  }
}

export async function org(id: number): Promise<OrgPageData | undefined> {
  const d = await django<DjOrg>('GET', `/organizations/${id}`)
  return d && orgPage(d)
}
const orgNow = async (id: number) => (await org(id))!

export async function orgForm() {
  const d = await django<{ fields: FieldInfo[] }>('GET', '/organizations/form')
  return d && { groups: [{ title: t('Organization Information'), fields: d.fields.map(field) }] }
}

export async function orgAdd(values: Record<string, unknown>) {
  return { ok: true, id: (await django<{ id: number }>('POST', '/organizations', { values }))!.id }
}

export async function orgDelete(ids: number[]) {
  let done = 0
  let why: unknown
  for (const id of ids) {
    try { await django('DELETE', `/organizations/${id}`); done++ } catch (e) { why = e }
  }
  if (!done) throw why
  return { ok: true, done, failed: ids.length - done }
}

export async function orgSave(id: number, s: OrgSettings) {
  return orgPage((await django<DjOrg>('PATCH', `/organizations/${id}`, {
    values: s.values, domain: s.domain, manager: s.manager, collaborate_all: s.collabAll, collaborate_primary: s.collabPrimary,
    assign_manager: s.assignManager, sharing: s.sharing.replace('sharing-', ''), primary_contacts: s.contacts,
  }))!)
}

export async function orgMembers(id: number, o: { op: 'add'; userId: number } | { op: 'remove'; userIds: number[] }) {
  if (o.op === 'add') await django('POST', `/organizations/${id}/users`, { user: o.userId })
  else for (const u of o.userIds) await django('DELETE', `/organizations/${id}/users/${u}`)
  return orgNow(id)
}

export async function orgNote(id: number, note: string) {
  await django('POST', `/organizations/${id}/notes`, { note })
  return orgNow(id)
}
