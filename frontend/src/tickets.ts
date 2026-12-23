// The ticket routes of /api/v1, in the shapes the screens use. Used when there is a Django session.
import { django } from './django'
import { t } from './i18n'
import { moment, setZone, wall, when } from './when'
import type { EntrySeed, BulkResult, CreateOptions, CreatePayload, Entry, FieldInfo, FieldsData, Options, PostPayload, Relations, ReplyOptions, Ticket, TicketList, TicketState } from './api'

type Person = { id: number; name: string } | null
export type DjEntry = {
  id: number; type: string; poster: string; title: string; html: string; avatar: string; edited: boolean; created: string
  staff: Person; user: Person; editable?: boolean
  attachments: { id: number; name: string; size: number; type: string; inline: boolean }[]
}
type DjEvent = { id: number; html: string; created: string; who: string; avatar: string }
type Can = { reply: boolean; close: boolean; assign: boolean; edit: boolean; transfer: boolean; delete: boolean; refer?: boolean; answer?: boolean }
type DjSummary = {
  id: number; number: string; subject: string; status: { id: number; name: string; state: string } | null
  priority: { name: string } | null; department: { name: string } | null; assignee: Person; team: Person
  user: { name: string; email: string | null } | null; source: string; is_overdue: boolean; is_answered: boolean
  created: string; updated: string; can: Can
}
type DjTicket = DjSummary & {
  help_topic: string | null; due: string | null; lock: { mine: boolean; by: string; expires: string } | null
  thread: { entries: DjEntry[]; events?: DjEvent[] }
}
type Named = { id: number; name: string }

type Me = { display_timezone: string; is_admin: boolean }
let asked: Promise<Me | undefined> | null = null
const me = () => (asked ??= django<Me>('GET', '/me').catch(() => { asked = null; return undefined }))
export const agentZone = (lang?: string) => me().then((m) => { if (m) setZone(m.display_timezone, lang) })
export const isAdmin = async () => !!(await me())?.is_admin

export function entry(ticket: number, e: DjEntry, base = `/api/v1/tickets/${ticket}`): Entry {
  const files = e.attachments.filter((a) => !a.inline)
  const system = !e.staff && !e.user && e.poster === 'SYSTEM'
  return {
    id: e.id, type: system ? 'system' : (e.type as Entry['type']), poster: e.staff?.name ?? e.user?.name ?? e.poster,
    title: e.title, created: when(e.created), edited: e.edited, attachments: e.attachments.length,
    files: files.map((a) => ({ name: a.name, size: a.size, type: a.type, url: `${base}/attachments/${a.id}` })),
    avatar: e.avatar || null, ts: Date.parse(e.created), html: e.html, editable: e.editable,
  }
}

const event = (e: DjEvent): Entry => ({
  id: -e.id, type: 'event', poster: e.who, title: '', created: when(e.created), edited: false, attachments: 0, files: [],
  avatar: e.avatar || null, ts: Date.parse(e.created), html: `${e.html} ${when(e.created)}`,
})

export function state(d: DjSummary): TicketState {
  const closed = d.status?.state === 'closed' // the agent on a closed ticket is who closed it
  const agent = !closed && d.assignee ? d.assignee : null
  return {
    status: d.status?.name ?? null, statusId: d.status?.id ?? null, state: d.status?.state ?? null,
    assignee: agent?.name ?? d.team?.name ?? null,
    assigneeKey: agent ? `staff:${agent.id}` : d.team ? `team:${d.team.id}` : '',
    updated: when(d.updated), overdue: d.is_overdue,
    can: { ...d.can, note: true, status: true },
  }
}

export async function ticket(id: number, audit: boolean): Promise<Ticket | undefined> {
  await agentZone()
  const d = await django<DjTicket>('GET', `/tickets/${id}`)
  if (!d) return undefined
  const thread = [...d.thread.entries.map((e) => entry(id, e)), ...(d.thread.events ?? []).map(event)]
    .sort((a, b) => a.ts - b.ts || Number(b.type === 'event') - Number(a.type === 'event') || Math.abs(a.id) - Math.abs(b.id))
  return {
    ...state(d), audit, id: d.id, number: d.number, subject: d.subject, priority: d.priority?.name ?? null,
    department: d.department?.name ?? null, helpTopic: d.help_topic, source: d.source.charAt(0).toUpperCase() + d.source.slice(1),
    requester: { name: d.user?.name ?? null, email: d.user?.email ?? '' }, created: when(d.created),
    due: d.due ? when(d.due) : null, answered: d.is_answered, thread, csrf: '',
    lock: d.lock && { mine: d.lock.mine, by: d.lock.by, seconds: Math.max(0, Math.round((Date.parse(d.lock.expires) - Date.now()) / 1000)) },
  }
}

const DATE_COLUMNS = ['created', 'lastupdate', 'est-duedate', 'duedate', 'closed']

export async function table(query: URLSearchParams): Promise<TicketList | undefined> {
  await agentZone()
  const d = await django<TicketList>('GET', '/tickets/table?' + query)
  if (!d) return undefined
  const dates = d.columns.map((c) => DATE_COLUMNS.includes(c.kind))
  const search = d.queue.id === 0
  const words = query.get('q')
  return {
    ...d,
    queue: search ? { id: 0, name: words ? t('Search: %s', words) : t('Advanced Search') } : d.queue,
    rows: d.rows.map((r) => ({ ...r, cells: r.cells.map((c, i) => (dates[i] ? when(c) : c)) })),
  }
}

type DjOptions = { statuses: Options['statuses']; agents: Named[]; teams: Named[] }
export async function options(id?: number): Promise<Options | undefined> {
  const d = await django<DjOptions>('GET', id ? `/tickets/${id}/options` : '/tickets/options')
  return d && {
    statuses: d.statuses,
    agents: d.agents.map((a) => ({ key: `staff:${a.id}`, name: a.name })),
    teams: d.teams.map((a) => ({ key: `team:${a.id}`, name: a.name })),
  }
}

export const assignee = (key: string) => {
  if (!key) return null
  const [kind, id] = key.split(':')
  return { [kind!]: Number(id) }
}
const change = (field: 'status' | 'assignee', value: string) => (field === 'status' ? { status: Number(value) } : { assignee: assignee(value) })

export async function changeOne(id: number, field: 'status' | 'assignee', value: string): Promise<TicketState> {
  return state((await django<DjSummary>('PATCH', `/tickets/${id}`, change(field, value)))!)
}

export async function changeMany(ids: number[], field: 'status' | 'assignee', value: string): Promise<BulkResult> {
  const d = (await django<{ done: number; failed: { id: number; number: string; detail: string }[] }>('POST', '/tickets/bulk', { ids, ...change(field, value) }))!
  return { ok: !d.failed.length, done: d.done, failed: d.failed.map((f) => ({ id: f.id, number: f.number, message: f.detail })) }
}

export type BulkExtra = { department: number; refer: boolean; comments: string } | { delete: true }
export async function bulkMore(ids: number[], extra: BulkExtra): Promise<BulkResult> {
  const d = (await django<{ done: number; failed: { id: number; number: string; detail: string }[] }>('POST', '/tickets/bulk', { ids, ...extra }))!
  return { ok: !d.failed.length, done: d.done, failed: d.failed.map((f) => ({ id: f.id, number: f.number, message: f.detail })) }
}

export type ReferralKind = 'staff' | 'team' | 'department'
export type Referrals = { results: { id: number; type: ReferralKind; name: string }[]; targets: Record<ReferralKind, { id: number; name: string }[]> }
export const referrals = async (id: number) => (await django<Referrals>('GET', `/tickets/${id}/referrals`))!
export const refer = (id: number, type: ReferralKind, target: number, comments: string) => django('POST', `/tickets/${id}/referrals`, { type, id: target, comments })
export const removeReferral = (id: number, referral: number) => django('DELETE', `/tickets/${id}/referrals/${referral}`)

export type EntrySource = { title: string; body: string; format: string; can_resend: boolean; history: { body: string; format: string }[] }
// base is "/tickets/{id}" or "/tasks/{id}"
export const entrySource = async (base: string, entry: number) => (await django<EntrySource>('GET', `${base}/entries/${entry}`))!
export const saveEntry = (base: string, entry: number, body: { title: string; body: string; resend: boolean; signature: string }) => django('PUT', `${base}/entries/${entry}`, body)

export type DraftKind = 'response' | 'note'
export const draft = async (id: number, kind: DraftKind) => (await django<{ body: string }>('GET', `/tickets/${id}/drafts/${kind}`))?.body ?? ''
export const saveDraft = (id: number, kind: DraftKind, body: string) => django('PUT', `/tickets/${id}/drafts/${kind}`, { body })

export async function upload(files: File[]): Promise<string[]> {
  if (!files.length) return []
  const form = new FormData()
  files.forEach((f) => form.append('file', f))
  return (await django<{ results: { token: string }[] }>('POST', '/uploads', form))!.results.map((r) => r.token)
}

// pictures pasted into the editor are data: URLs; they travel as uploads the text refers to
export async function pictures(html: string): Promise<{ html: string; tokens: string[] }> {
  if (!html.includes('data:image/')) return { html, tokens: [] }
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const images = [...doc.querySelectorAll('img[src^="data:image/"]')]
  const files = images.map((img, i) => {
    const [head = '', data = ''] = (img.getAttribute('src') ?? '').split(',')
    const type = head.slice(5).split(';')[0] ?? ''
    return new File([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))], `image${i + 1}.${type.split('/')[1]}`, { type })
  })
  const tokens = await upload(files)
  images.forEach((img, i) => img.setAttribute('src', `cid:${tokens[i]?.split('.')[1]}`))
  return { html: doc.body.innerHTML, tokens }
}

export async function post(p: PostPayload, files: File[]): Promise<Entry> {
  const sent = await pictures(p.html ?? '')
  const d = (await django<{ entry: DjEntry }>('POST', `/tickets/${p.id}/entries`, {
    type: p.kind === 'reply' ? 'response' : 'note', body: p.html === undefined ? p.text : sent.html, format: p.html === undefined ? 'text' : 'html',
    reply_to: p.replyTo ?? 'all', status: p.statusId ?? null, signature: p.signature ?? 'none', attachments: [...await upload(files), ...sent.tokens],
  }))!
  return entry(p.id, d.entry)
}

export async function replyOptions(id: number): Promise<ReplyOptions | undefined> {
  const d = await django<{ rich_text: boolean; canned: ReplyOptions['canned']; signatures: ReplyOptions['signatures']; default_signature: string }>('GET', `/tickets/${id}/reply-options`)
  return d && { richText: d.rich_text, canned: d.canned, signatures: d.signatures, defaultSignature: d.default_signature }
}

// ---- fields

// rich text of a long-text field, as the plain text its box edits
const plain = (html: string) => new DOMParser().parseFromString(html.replace(/<br\s*\/?>|<\/p>/g, '$&\n'), 'text/html').body.textContent?.trim() ?? ''

export function field(f: FieldInfo): FieldInfo {
  if (f.kind === 'memo' && typeof f.value === 'string' && f.value.includes('<')) return { ...f, value: plain(f.value), display: plain(f.value) }
  if ((f.kind as string) === 'files') {
    const held = f.value as unknown as NonNullable<FieldInfo['held']>
    return { ...f, kind: 'file', held, value: held.map((x) => String(x.id)) }
  }
  if (f.key === 'duedate' && f.value) {
    const at = new Date(String(f.value).replace(' ', 'T') + 'Z')
    return { ...f, value: wall(at), display: when(at.toISOString()) }
  }
  return f
}
const fieldsData = (d: FieldsData): FieldsData => ({ head: d.head.map(field), core: d.core.map(field), forms: d.forms.map((g) => ({ title: g.title, fields: g.fields.map(field) })) })

export async function fields(id: number): Promise<FieldsData | undefined> {
  await agentZone()
  const d = await django<FieldsData>('GET', `/tickets/${id}/fields`)
  return d && fieldsData(d)
}

export async function saveField(id: number, key: string, value: unknown, comments: string): Promise<{ ok: boolean }> {
  const sent = key === 'duedate' && value ? moment(String(value)).toISOString().slice(0, 16).replace('T', ' ') : value
  await django('PATCH', `/tickets/${id}/fields/${key}`, { value: sent, comments })
  return { ok: true }
}

export async function transfer(id: number, deptId: number, comments: string, refer: boolean): Promise<TicketState & { department: string | null }> {
  const d = (await django<DjSummary>('POST', `/tickets/${id}/transfer`, { department: deptId, comments, refer }))!
  return { ...state(d), department: d.department?.name ?? null }
}

export async function answered(id: number, value: boolean): Promise<TicketState> {
  return state((await django<DjSummary>('PATCH', `/tickets/${id}`, { is_answered: value }))!)
}

// ---- people and relations

type DjRelations = Omit<Relations, 'collaborators'> & { collaborators: { user: { id: number; name: string; email: string | null }; active: boolean }[] }
export async function relations(id: number): Promise<Relations | undefined> {
  await agentZone()
  const d = await django<DjRelations>('GET', `/tickets/${id}/relations`)
  return d && {
    ...d,
    collaborators: d.collaborators.map((c) => ({ id: c.user.id, name: c.user.name, email: c.user.email ?? '', active: c.active })),
    tasks: d.tasks.map((k) => ({ ...k, due: k.due ? when(k.due) : null })),
  }
}

export async function people(id: number, op: string, extra: { userId?: number; collabId?: number }): Promise<{ ticket: TicketState } & Relations> {
  const at = `/tickets/${id}`
  if (op === 'owner') await django('PUT', `${at}/requester`, { user: extra.userId })
  else if (op === 'addcc') await django('POST', `${at}/collaborators`, { user: extra.userId })
  else if (op === 'delcc') await django('DELETE', `${at}/collaborators/${extra.collabId}`)
  else if (op === 'ban') await django('PUT', `${at}/ban`)
  else if (op === 'unban') await django('DELETE', `${at}/ban`)
  else await django('PATCH', at, { is_overdue: true })
  const now = (await django<DjSummary>('GET', at))!
  return { ...(await relations(id))!, ticket: state(now) }
}

export async function merge(id: number, mode: string, numbers: string[], participants: boolean): Promise<Relations> {
  if (mode === 'unlink') await django('DELETE', `/tickets/${id}/merge`)
  else await django('POST', `/tickets/${id}/merge`, { mode, tickets: numbers, participants: participants ? 'all' : 'parent' })
  return (await relations(id))!
}

// ---- opening a ticket

export async function createOptions(): Promise<CreateOptions | undefined> {
  const d = await django<{ topics: Named[]; priorities: Named[]; sources: CreateOptions['sources']; departments: Named[]; defaults: { topic: number | null; priority: number; source: string }; rich_text: boolean; can_assign: boolean }>('GET', '/tickets/create-options')
  return d && {
    topics: d.topics, priorities: d.priorities, sources: d.sources, depts: d.departments,
    defaults: { topicId: d.defaults.topic ?? 0, priority: d.defaults.priority, source: d.defaults.source },
    richText: d.rich_text, canAssign: d.can_assign, csrf: '',
  }
}

export const entrySeed = async (id: number) => django<EntrySeed>('GET', `/thread-entries/${id}/seed`)

export async function topicForm(id: number): Promise<{ title: string; fields: FieldInfo[] }[] | undefined> {
  const d = await django<{ groups: { title: string; fields: FieldInfo[] }[] }>('GET', `/help-topics/${id}/form`)
  return d && d.groups.map((g) => ({ title: g.title, fields: g.fields.filter((f) => (f.kind as string) !== 'files') })).filter((g) => g.fields.length)
}

export async function create(p: CreatePayload, files: File[]): Promise<{ id: number; number: string }> {
  await agentZone()
  const sent = await pictures(p.html ?? '')
  const d = (await django<{ id: number; number: string }>('POST', '/tickets', {
    user: p.uid, email: p.email, name: p.name, topic: p.topicId, department: p.deptId ?? null, source: p.source, subject: p.subject,
    text: p.text, html: sent.html, priority: p.priority || null, assignee: p.assignee ? assignee(p.assignee) : null,
    duedate: p.duedate ? moment(p.duedate).toISOString() : null, note: p.note ?? '', notify: p.notify, fields: p.fields ?? {},
    attachments: [...await upload(files), ...sent.tokens], from_entry: p.from_entry ?? null,
  }))!
  return { id: d.id, number: d.number }
}
