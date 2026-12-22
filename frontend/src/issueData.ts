// The issues screens of /api/v1, in the shapes they use. Used when there is a Django session.
import { django } from './django'
import { t } from './i18n'
import { when } from './when'
import { agentZone, isAdmin } from './tickets'
import type { IssueDetail, IssueList, IssueOpt, IssueRow, SvcList, SvcRow } from './api'

const words: Record<string, () => string> = {
  Investigating: () => t('Investigating'), 'In Progress': () => t('In Progress'), Monitoring: () => t('Monitoring'), Resolved: () => t('Resolved'),
  Informational: () => t('Informational'), Minor: () => t('Minor'), Major: () => t('Major'), 'Critical outage': () => t('Critical outage'),
  Operational: () => t('Operational'), 'Degraded performance': () => t('Degraded performance'), Outage: () => t('Outage'),
  'No check': () => t('No check'), 'Web address (HTTP/HTTPS)': () => t('Web address (HTTP/HTTPS)'), 'TCP port': () => t('TCP port'),
  'Heartbeat (the system calls us)': () => t('Heartbeat (the system calls us)'), Agent: () => t('Agent'), System: () => t('System'),
}
const seen = (v: string) => words[v]?.() ?? v
const options = (list: IssueOpt[]) => list.map((o) => ({ value: o.value, label: seen(o.label) }))
const SEVERITY: Record<string, string> = { info: 'Informational', minor: 'Minor', major: 'Major', critical: 'Critical outage' }
const STAGE: Record<string, string> = { investigating: 'Investigating', in_progress: 'In Progress', monitoring: 'Monitoring', resolved: 'Resolved' }
const STATE: Record<string, string> = { operational: 'Operational', degraded: 'Degraded performance', outage: 'Outage' }

type DjRow = { id: number; title: string; severity: string; stage: string; services: { id: number; name: string }[]; updated: string }
const row = (r: DjRow): IssueRow => ({
  id: r.id, title: r.title, severity: r.severity, severityLabel: seen(SEVERITY[r.severity] ?? r.severity),
  stage: r.stage, stageLabel: seen(STAGE[r.stage] ?? r.stage), services: r.services, updated: when(r.updated),
})

export async function list(): Promise<IssueList | undefined> {
  await agentZone()
  const d = await django<{
    overall: IssueList['overall']; results: DjRow[]; services: IssueList['services']; options: { severity: IssueOpt[]; stage: IssueOpt[] }
    public?: boolean; subscribers?: IssueList['subscribers']; last_mail?: IssueList['lastMail']
  }>('GET', '/issues')
  return d && {
    overall: d.overall, rows: d.results.map(row), services: d.services, admin: await isAdmin(), severities: options(d.options.severity),
    stages: options(d.options.stage), csrf: '', public: d.public, subscribers: d.subscribers,
    lastMail: d.last_mail && { ...d.last_mail, time: when(new Date(Number(d.last_mail.time) * 1000).toISOString()) },
  }
}

// the update routes are under their issue; the screen only names the update
const issueOf = new Map<number, number>()

export async function issue(id: number): Promise<IssueDetail | undefined> {
  await agentZone()
  const d = await django<DjRow & {
    description: string; created: string; by: string; resolved: string | null
    updates: { id: number; staff: string; created: string; stage: string | null; public: boolean; body: string; can_edit: boolean }[]
  }>('GET', `/issues/${id}`)
  if (!d) return undefined
  d.updates.forEach((u) => issueOf.set(u.id, id))
  return {
    issue: { ...row(d), description: d.description, created: when(d.created), by: seen(d.by), resolved: d.resolved ? when(d.resolved) : '' },
    updates: d.updates.map((u) => ({
      id: u.id, staff: seen(u.staff), created: when(u.created), stage: u.stage, stageLabel: u.stage ? seen(STAGE[u.stage] ?? u.stage) : '',
      public: u.public, body: u.body, canTouch: u.can_edit,
    })),
    admin: await isAdmin(), csrf: '',
  }
}

export async function save(p: { id?: number; title: string; description?: string; severity: string; services: number[] }) {
  const body = { title: p.title, description: p.description ?? '', severity: p.severity, services: p.services }
  if (p.id) { await django('PATCH', `/issues/${p.id}`, body); return { ok: true, id: p.id } }
  return { ok: true, id: (await django<{ id: number }>('POST', '/issues', body))!.id }
}

export async function update(p: { id: number; body: string; stage: string; is_public: boolean }) {
  await django('POST', `/issues/${p.id}/updates`, { body: p.body, stage: p.stage, is_public: p.is_public })
  return { ok: true }
}

export async function editUpdate(p: { uid: number; body: string; is_public: boolean }) {
  await django('PATCH', `/issues/${issueOf.get(p.uid)}/updates/${p.uid}`, { body: p.body, is_public: p.is_public })
  return { ok: true }
}

export async function deleteUpdate(uid: number) {
  await django('DELETE', `/issues/${issueOf.get(uid)}/updates/${uid}`)
  return { ok: true }
}

export async function remove(id: number) {
  await django('DELETE', `/issues/${id}`)
  return { ok: true }
}

export const visibility = async (pub: boolean) => ({ ok: true, public: (await django<{ public: boolean }>('PATCH', '/issues', { public: pub }))!.public })

export async function mailTest() {
  return { ok: true, message: (await django<{ message: string }>('POST', '/issues/notification-tests'))!.message }
}

type DjService = {
  id: number; name: string; description: string; state: string
  check: { type: string; target: string; expect: string; auto: boolean; ok: boolean | null; message: string; last: string | null; down_by_check: boolean; beat_url: string }
}
const service = (s: DjService): SvcRow => ({
  id: s.id, name: s.name, description: s.description, state: s.state, stateLabel: seen(STATE[s.state] ?? s.state),
  check: {
    type: s.check.type, target: s.check.target, expect: s.check.expect, auto: s.check.auto, ok: s.check.ok, msg: s.check.message,
    last: s.check.last ? when(s.check.last) : '', autoDown: s.check.down_by_check, beatUrl: s.check.beat_url,
  },
})

export async function services(): Promise<SvcList | undefined> {
  await agentZone()
  const d = await django<{ results: DjService[]; options: { state: IssueOpt[]; check_type: IssueOpt[] } }>('GET', '/issues/services')
  return d && { rows: d.results.map(service), admin: await isAdmin(), states: options(d.options.state), checkTypes: options(d.options.check_type), csrf: '' }
}

export async function serviceAct(p: Record<string, unknown>) {
  const at = `/issues/services/${p.id}`
  if (p.action === 'add') await django('POST', '/issues/services', { name: p.name, description: p.description })
  else if (p.action === 'delete') await django('DELETE', at)
  else if (p.action === 'state') await django('PATCH', at, { state: p.state })
  else if (p.action === 'move') await django('PATCH', at, { move: p.dir })
  else if (p.action === 'check-run') await django('PATCH', at, { run_check: true })
  else await django('PATCH', at, { check: { type: p.type, target: p.target, expect: p.expect, auto: p.auto } })
  return { ok: true }
}
