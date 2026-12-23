// The admin screens' routes answered by /api/v1. read() and write() return undefined for a route that is not moved yet
// (and without a Django session), so that the PHP route serves it.
import { django, hasSession } from './django'
import { t } from './i18n'
import { when } from './when'
import { agentZone } from './tickets'
import * as manage from './manageData'

/* eslint-disable @typescript-eslint/no-explicit-any */
type Any = Record<string, any>
type Params = Record<string, string | number | undefined>
type Named = { id: number; name: string }
export type Saved = { ok: true; id?: number; message?: string; warn?: string }
const PAGE = 25

const api = async <T = Any>(method: string, path: string, body?: unknown) => (await django<T>(method, path, body)) as T
const list = async (path: string) => (await api<{ results: Any[] }>('GET', path)).results
const none = (v: unknown) => v || null
const nameIn = (all: Named[], id: number) => all.find((x) => x.id === id)?.name ?? ''
const updated = () => t('Successfully updated')

function paged(rows: Any[], p: Params) {
  const pages = Math.max(1, Math.ceil(rows.length / PAGE))
  const page = Math.min(pages, Number(p.p) || 1)
  return { rows: rows.slice((page - 1) * PAGE, page * PAGE), total: rows.length, page, pages, sort: p.sort, order: p.order, csrf: '' }
}
const ordering = (p: Params, names: Record<string, string> = {}, fallback = 'name') =>
  `ordering=${p.order === 'DESC' ? '-' : ''}${names[p.sort ?? ''] ?? p.sort ?? fallback}`

async function bulk(path: string, body: Any): Promise<Saved> {
  const d = await api<{ done: number[]; failed: { detail: string }[] }>('POST', path, body)
  if (!d.done.length && d.failed.length) throw new Error(d.failed[0]?.detail)
  return { ok: true, message: updated(), warn: d.failed[0]?.detail }
}
async function saved(base: string, id: number | undefined, body: Any, idOf: (d: Any) => number): Promise<Saved> {
  const d = await api(id ? 'PATCH' : 'POST', id ? `${base}/${id}` : base, body)
  return { ok: true, id: idOf(d), message: id ? updated() : t('Successfully added') }
}

const perms = (groups: Any[]) => groups.map((g) => ({ group: t(g.group), perms: g.permissions.map((p: Any) => ({ key: p.key, title: t(p.title), desc: t(p.description) })) }))

// ---- agents

async function agents(p: Params) {
  const [rows, form] = await Promise.all([
    list(`/agents?${ordering(p, { dept: 'department', login: 'last_login' })}&department=${p.did ?? ''}&team=${p.tid ?? ''}`),
    api('GET', '/agents/form'),
  ])
  return {
    ...paged(rows.map((a) => ({
      id: a.id, name: a.name, username: a.username, active: a.status === 'active', vacation: a.vacation, admin: a.admin, deptId: a.department_id,
      dept: a.department, created: a.created, login: a.last_login ?? '', self: a.self,
    })), p),
    depts: form.all_departments, teams: form.teams, roles: form.roles, permGroups: perms(form.groups),
  }
}

async function agent(id?: number) {
  const d = await api('GET', id ? `/agents/${id}` : '/agents/form')
  const v = d.values ?? {}
  const name = [v.firstname, v.lastname].filter(Boolean).join(' ')
  return {
    values: {
      id: v.id ?? 0, firstname: v.firstname ?? '', lastname: v.lastname ?? '', email: v.email ?? '', phone: v.phone ?? '', phone_ext: v.phone_ext ?? '',
      mobile: v.mobile ?? '', username: v.username ?? '', backend: v.backend ?? '', isadmin: !!v.admin, locked: !!v.locked,
      assigned_only: !!v.assigned_only, onvacation: !!v.vacation, notes: v.notes ?? '', dept_id: v.department ?? 0, role_id: v.role ?? 0,
      assign_use_pri_role: !!v.assign_use_primary_role, perms: v.permissions ?? [],
      access: (v.access ?? []).map((a: Any) => ({ ...a, name: nameIn(d.all_departments, a.id) })),
      teams: (v.teams ?? []).map((x: Any) => ({ ...x, name: nameIn(d.teams, x.id) })),
    },
    isNew: !id, name, primaryDepts: d.departments, allDepts: d.all_departments, roles: d.roles, teams: d.teams, backends: [], canSetPassword: true,
    twofa: v.two_factor ?? null, permGroups: perms(d.groups), self: !!v.self, csrf: '',
  }
}

const AGENT_FIELDS: Record<string, string> = { department: 'dept_id', role: 'role_id', admin: 'isadmin', vacation: 'onvacation', password: 'passwd1', permissions: 'perms', assign_use_primary_role: 'assign_use_pri_role' }

function agentSave(v: Any) {
  if (!v.id && v.passwd1 !== v.passwd2) throw Object.assign(new Error(t('Passwords do not match')), { errors: { passwd2: [t('Passwords do not match')] } })
  return saved('/agents', v.id, {
    firstname: v.firstname, lastname: v.lastname, email: v.email, username: v.username, phone: v.phone, phone_ext: v.phone_ext, mobile: v.mobile,
    backend: v.backend, notes: v.notes, ...(v.dept_id ? { department: v.dept_id } : {}), ...(v.role_id ? { role: v.role_id } : {}), admin: v.isadmin,
    locked: v.locked, assigned_only: v.assigned_only, vacation: v.onvacation, assign_use_primary_role: v.assign_use_pri_role, permissions: v.perms,
    access: v.access.map((a: Any) => ({ id: a.id, ...(a.role ? { role: a.role } : {}), alerts: a.alerts })),
    teams: v.teams.map((x: Any) => ({ id: x.id, alerts: x.alerts })),
    ...(v.id ? {} : { password: v.passwd1, change_password: !!v.change_passwd }),
  }, (d) => d.values.id)
}

// ---- teams and roles

const teams = async (p: Params) => paged((await list(`/teams?${ordering(p)}`)).map((r) => ({ ...r, leadId: 0 })), p)

async function team(id?: number) {
  const d = await api('GET', id ? `/teams/${id}` : '/teams/form')
  const v = d.values
  return {
    isNew: !id, agents: d.agents, csrf: '',
    values: { id: v?.id ?? 0, name: v?.name ?? '', isenabled: v?.enabled ?? true, lead_id: v?.lead ?? 0, noalerts: v ? !v.alerts : false, notes: v?.notes ?? '', members: v?.members ?? [] },
  }
}

const teamSave = (v: Any) => saved('/teams', v.id, {
  name: v.name, enabled: v.isenabled, alerts: !v.noalerts, lead: none(v.lead_id), notes: v.notes, members: v.members.map((m: Any) => ({ id: m.id, alerts: m.alerts })),
}, (d) => d.values.id)

async function role(id?: number) {
  const d = await api('GET', id ? `/roles/${id}` : '/roles/form')
  return { isNew: !id, permGroups: perms(d.groups), csrf: '', values: { id: d.values?.id ?? 0, name: d.values?.name ?? '', notes: d.values?.notes ?? '', perms: d.values?.permissions ?? [] } }
}

// ---- departments

const DEPT_STATUS: Record<string, () => string> = { active: () => t('Active'), disabled: () => t('Disabled'), archived: () => t('Archived') }

async function depts(p: Params) {
  await agentZone()
  const rows = await list(`/departments?view=admin&${ordering(p, { type: 'public' })}`)
  return paged(rows.map((r) => ({ ...r, status: DEPT_STATUS[r.status]?.() ?? r.status, active: r.status === 'active', created: r.created ? when(r.created) : '' })), p)
}

async function dept(id?: number) {
  const d = await api('GET', id ? `/departments/${id}` : '/departments/form')
  const v = d.values ?? {}
  return {
    isNew: !id, parents: d.parents, slas: d.slas, schedules: d.schedules, agents: d.agents, emails: d.emails, templates: d.templates, roles: d.roles,
    groupModes: d.alert_modes.map((m: Named) => ({ id: m.id, name: t(m.name) })), csrf: '',
    values: {
      id: v.id ?? 0, name: v.name ?? '', pid: v.parent ?? 0, status: v.status ?? 'active', ispublic: v.public ?? true, sla_id: v.sla ?? 0,
      schedule_id: v.schedule ?? 0, manager_id: v.manager ?? 0, assignment_flag: v.assignment ?? 'all', disable_auto_claim: !!v.disable_auto_claim,
      disable_reopen_auto_assign: !!v.disable_reopen_auto_assign, email_id: v.email ?? 0, tpl_id: v.template ?? 0,
      ticket_auto_response: v.ticket_auto_response ?? true, message_auto_response: v.message_auto_response ?? true,
      autoresp_email_id: v.autoresponse_email ?? 0, group_membership: v.alert_mode ?? 1, signature: v.signature ?? '', members: v.members ?? [],
      isDefault: !!v.default,
    },
  }
}

const DEPT_FIELDS: Record<string, string> = { parent: 'pid', public: 'ispublic', sla: 'sla_id', schedule: 'schedule_id', manager: 'manager_id', assignment: 'assignment_flag', email: 'email_id', template: 'tpl_id', autoresponse_email: 'autoresp_email_id', alert_mode: 'group_membership' }

const deptSave = (v: Any) => saved('/departments', v.id, {
  name: v.name, parent: none(v.pid), status: v.status, public: v.ispublic, sla: none(v.sla_id), schedule: none(v.schedule_id), manager: none(v.manager_id),
  assignment: v.assignment_flag, disable_auto_claim: v.disable_auto_claim, disable_reopen_auto_assign: v.disable_reopen_auto_assign,
  email: none(v.email_id), template: none(v.tpl_id), ticket_auto_response: v.ticket_auto_response, message_auto_response: v.message_auto_response,
  autoresponse_email: none(v.autoresp_email_id), alert_mode: v.group_membership, signature: v.signature,
  members: v.members.map((m: Any) => ({ id: m.id, ...(m.role ? { role: m.role } : {}), alerts: m.alerts })),
}, (d) => d.values.id)

// ---- logs, system information and assets

const LEVELS: Record<string, () => string> = { Error: () => t('ERROR'), Warning: () => t('WARN'), Debug: () => t('DEBUG') }
const text = (html: string) => new DOMParser().parseFromString(html, 'text/html').body.textContent ?? ''

async function logs(p: Params) {
  const q = new URLSearchParams(Object.entries({ page: p.p, type: p.type, from: p.startDate, to: p.endDate }).filter(([, v]) => v).map(([k, v]) => [k, String(v)]))
  const dir = p.order === 'ASC' ? '' : p.order === 'DESC' || !p.sort ? '-' : ''
  const d = await api<{ count: number; results: Any[] }>('GET', `/system-logs?${q}&ordering=${dir}${p.sort ?? 'date'}`)
  return {
    rows: d.results, total: d.count, page: Number(p.p) || 1, pages: Math.max(1, Math.ceil(d.count / PAGE)), sort: p.sort ?? 'date',
    order: dir ? 'DESC' : 'ASC', types: Object.entries(LEVELS).map(([id, name]) => ({ id, name: name() })), csrf: '',
  }
}

async function system() {
  const d = await api('GET', '/system/status')
  const db = d.database
  const size = (n: number | null) => (n === null ? '—' : `${n.toFixed(2)} MiB`)
  return {
    csrf: '', server: [['Django', d.server.django], ['Python', d.server.python], ...(db.version ? [['MySQL', db.version]] : [])],
    osticketLatest: '', osticketUpToDate: false, upgrade: '', helpdesk: d.helpdesk, extensions: [], settings: [], audit: false,
    database: [
      [t('Schema'), `${db.name} (${db.host})`], [t('Schema Signature'), db.schema_signature], [t('Space Used'), size(db.size_mib)],
      [t('Space for Attachments'), size(db.attachments_mib)], [t('Timezone'), db.timezone],
    ],
    languages: d.languages.map((l: Any) => ({ ...l, path: `${l.code}.phar`, forVersion: l.for_version })),
  }
}

// ---- the table of moved routes

const audits = (p: Params) => api('GET', `/audits?${query(p)}`)
const query = (p: Params) => new URLSearchParams(Object.entries(p).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)])).toString()

const READ: Record<string, (p: Params) => Promise<unknown>> = {
  adminaudits: audits,
  adminagents: agents, adminagent: (p) => agent(Number(p.id) || undefined),
  adminteams: teams, adminteam: (p) => team(Number(p.id) || undefined),
  adminroles: async (p) => paged(await list('/roles'), p), adminrole: (p) => role(Number(p.id) || undefined),
  admindepts: depts, admindept: (p) => dept(Number(p.id) || undefined),
  adminlogs: logs,
  adminlog: async (p) => { const d = await api('GET', `/system-logs/${p.id}`); return { ...d, text: text(d.text) } },
  adminsystem: system,
  adminassets: async () => ({ rows: await list('/assets'), csrf: '' }),
}

const WRITE: Record<string, (b: Any) => Promise<Saved>> = {
  adminagentsave: agentSave,
  adminagentpasswd: async (b) => {
    if (!b.welcome_email && (!b.passwd1 || b.passwd1 !== b.passwd2)) throw new Error(t('Passwords do not match'))
    await api('PUT', `/agents/${b.id}/password`, { welcome_email: !!b.welcome_email, password: b.passwd1, change_password: !!b.change_passwd })
    return { ok: true, message: updated() }
  },
  adminagentreset2fa: async (b) => { await api('DELETE', `/agents/${b.id}/two-factor`); return { ok: true } },
  adminagentmass: (b) => bulk('/agents/bulk', {
    ids: b.ids, action: b.action, ...(b.action === 'permissions' ? { permissions: b.perms } : {}),
    ...(b.action === 'department' ? { department: b.dept_id, role: b.role_id, keep_access: !!b.eavesdrop } : {}),
  }),
  adminteamsave: teamSave, adminteammass: (b) => bulk('/teams/bulk', b),
  adminrolesave: (v) => saved('/roles', v.id, { name: v.name, notes: v.notes, permissions: v.perms }, (d) => d.values.id),
  adminrolemass: (b) => bulk('/roles/bulk', b),
  admindeptsave: deptSave, admindeptmass: (b) => bulk('/departments/bulk', b),
  adminlogmass: (b) => bulk('/system-logs/bulk', b),
  adminsystemcheck: async () => { await api('POST', '/system/update-checks'); return { ok: true } },
  adminassetdelete: async (b) => { await api('DELETE', `/assets/${encodeURIComponent(b.name)}`); return { ok: true } },
}

const ERROR_NAMES: Record<string, Record<string, string>> = {
  adminagentsave: AGENT_FIELDS, adminteamsave: { enabled: 'isenabled', lead: 'lead_id' }, adminrolesave: { permissions: 'perms' }, admindeptsave: DEPT_FIELDS,
}

export async function read(route: string, p: Params): Promise<unknown> {
  const run = READ[route]
  if (route.startsWith('manage')) return (await hasSession()) ? manage.read(route, p) : undefined
  return route in READ && (await hasSession()) ? run!(p) : undefined
}

export async function write(route: string, body: unknown): Promise<Saved | undefined> {
  const run = WRITE[route]
  if (route.startsWith('manage')) return (await hasSession()) ? (manage.write(route, body as Any) as Promise<Saved | undefined>) : undefined
  return route in WRITE && (await hasSession()) ? run!(body as Any) : undefined
}

export async function writeForm(route: string, body: unknown, files: File[]): Promise<unknown> {
  return (await hasSession()) ? manage.writeForm(route, body as Any, files) : undefined
}

/** A form's save: the errors of its fields come back under the names the form uses. */
export async function save(route: string, body: unknown): Promise<{ ok: true; r: Saved } | { ok: false; message: string; errors: Record<string, string> } | undefined> {
  try {
    const r = await write(route, body)
    return r && { ok: true, r }
  } catch (e) {
    const names = ERROR_NAMES[route] ?? {}
    const res = route.split('&res=')[1]
    const errors = Object.entries((e as { errors?: Record<string, string[]> }).errors ?? {}).map(([k, v]) => [res ? manage.errorName(res, k) : names[k] ?? k, ([] as string[]).concat(v)[0] ?? ''])
    return { ok: false, message: e instanceof Error ? e.message : String(e), errors: Object.fromEntries(errors) }
  }
}

export const EXPORTS = { agents: '/api/v1/agents/export' }
