import { django } from './django'
import { ActionsMenu, type MenuItem } from './ActionsMenu'
import { useEffect, useState } from 'react'
import { Dialog } from './Actions'
import { hasAudit, adminGet, adminSend, AuthError } from './api'
import { EXPORTS, save } from './adminData'
import { AuditDialog } from './Audit'
import { t } from './i18n'
import Translations from './Translations'
import { SkPage } from './Skeleton'

/* ---------- shared pieces ---------- */
const msg = (e: unknown) => (e instanceof Error ? e.message : t('Something went wrong'))
const fail = (e: unknown, set: (m: string) => void) => { if (e instanceof AuthError) location.href = '/scp/login.php'; else set(msg(e)) }
type Opt = { id: number; name: string }
type Group = { group: string; perms: { key: string; title: string; desc: string }[] }
type Res = { ok?: boolean; id?: number; message?: string; warn?: string; errors?: Record<string, string> }

function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [n, setN] = useState(0)
  useEffect(() => {
    let live = true
    load().then((d) => { if (live) { setData(d); setError('') } }).catch((e) => { if (live) fail(e, setError) })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n])
  return { data, error, reload: () => setN((x) => x + 1) }
}
const Notice = ({ err, note, warn }: { err?: string; note?: string; warn?: string }) => <>{err && <div className="state err" role="alert">{err}</div>}{warn && <div className="state err" role="status">{warn}</div>}{note && <div className="state ok" role="status">{note}</div>}</>
const Fe = ({ e }: { e?: string }) => (e ? <small className="error" role="alert">{e}</small> : null)
const Sel = ({ value, onChange, opts, none }: { value: number | string; onChange: (v: number) => void; opts: Opt[]; none?: string }) => (
  <select value={value} onChange={(e) => onChange(Number(e.target.value))}>{none !== undefined && <option value={0}>— {none} —</option>}{opts.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
)
const Loading = ({ error }: { error: string }) => <div className="users"><Notice err={error} />{!error && <SkPage />}</div>
const Bool = ({ on, yes, no }: { on: boolean; yes: string; no: string }) => <span className={'issue-badge ' + (on ? 'stage-resolved' : 'sev-major')}>{on ? yes : no}</span>
const flash = (n: { message?: string; warn?: string }) => (n.message ? { note: n.message, warn: '' } : { note: '', warn: n.warn ?? '' })

function Tabs({ tabs, cur, onPick }: { tabs: [string, string][]; cur: string; onPick: (k: string) => void }) {
  return <div className="admtabs" role="tablist">{tabs.map(([k, l]) => <button key={k} type="button" role="tab" aria-selected={cur === k} className={cur === k ? 'on' : ''} onClick={() => onPick(k)}>{l}</button>)}</div>
}

function PermBoxes({ groups, value, onChange }: { groups: Group[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="admperms">
      {groups.map((g) => (
        <fieldset key={g.group} className="dfield"><legend>{g.group}</legend>
          {g.perms.map((p) => (
            <label className="check" key={p.key}><input type="checkbox" checked={value.includes(p.key)} onChange={(e) => onChange(e.target.checked ? [...value, p.key] : value.filter((x) => x !== p.key))} /> <strong>{p.title}</strong> <span className="muted">— {p.desc}</span></label>
          ))}
        </fieldset>))}
    </div>
  )
}

/* a list with sortable headings, tick boxes, mass actions and paging */
type Col<R> = { key: string; label: string; sort?: string; cell: (r: R) => React.ReactNode }
type Act = { id: string; label: string; danger?: boolean; ask?: string }
type ServerList = { cols: { k: string; label: string; sort: string }[]; acts: { id: string; label: string; danger: boolean; ask: string }[]; title: string; add: string }
const cellOf = (v: unknown): React.ReactNode => (v && typeof v === 'object' && 'badge' in (v as object) ? <Bool on={(v as { badge: boolean }).badge} yes={(v as { label: string }).label} no={(v as { label: string }).label} /> : (v as React.ReactNode) ?? '')
type ListData<R> = { rows: R[]; total: number; page: number; pages: number; sort?: string; order?: string; csrf: string }
function AdminList<R extends { id: number }>({ title, route, mass, cols, acts, newHref, newLabel, onOpen, extra, filters, params, canPick, rowHref, empty, exportHref, fromServer, children }: {
  fromServer?: boolean; title: string; route: string; mass: string; cols: Col<R>[]; acts: Act[]; newHref?: string; newLabel?: string; onOpen?: (r: R) => void; extra?: (d: ListData<R>) => Record<string, unknown>
  filters?: (set: (k: string, v: string) => void, p: Record<string, string>, d: ListData<R>) => React.ReactNode; params?: Record<string, string>; canPick?: (r: R) => boolean
  rowHref?: (r: R) => string; empty: string; exportHref?: string; children?: (d: ListData<R>, reload: () => void, say: (n: { message?: string; warn?: string }) => void) => React.ReactNode
}) {
  const [p, setP] = useState<Record<string, string>>({ page: '1', ...(params ?? {}) })
  const { data, error, reload } = useLoad<ListData<R>>(() => adminGet<ListData<R>>(route, { p: p.page, q: p.q, sort: p.sort, order: p.order, did: p.did, tid: p.tid, res: p.res, type: p.type, startDate: p.startDate, endDate: p.endDate }), [route, JSON.stringify(p)])
  const [sel, setSel] = useState<number[]>([])
  const [err, setErr] = useState('')
  const [note, setNote] = useState('')
  const [warn, setWarn] = useState('')
  const [ask, setAsk] = useState<Act | null>(null)
  const say = (n: { message?: string; warn?: string }) => { const f = flash(n); setNote(f.note); setWarn(f.warn) }
  if (!data) return <Loading error={error} />
  const d = data as ListData<R> & ServerList
  if (fromServer) { cols = d.cols.map((c) => ({ key: c.k, label: c.label, sort: c.sort || undefined, cell: (r: R) => cellOf((r as unknown as Record<string, unknown>)[c.k]) })); acts = d.acts.map((x) => ({ id: x.id, label: x.label, danger: x.danger, ask: x.ask ? t('Delete the selected items? This cannot be undone.') : undefined })); title = d.title; newLabel = d.add }
  const set = (k: string, v: string) => { setSel([]); setP((c) => ({ ...c, [k]: v, ...(k === 'page' ? {} : { page: '1' }) })) }
  const sort = (s: string) => { setSel([]); setP((c) => ({ ...c, sort: s, order: c.sort === s && c.order !== 'DESC' ? 'DESC' : 'ASC', page: '1' })) }
  const pickable = d.rows.filter((r) => !canPick || canPick(r))
  async function run(a: Act) {
    setErr(''); setNote(''); setWarn('')
    try { const r = await adminSend<Res>(mass, d.csrf, { action: a.id, ids: sel, ...(extra ? extra(d) : {}) }); say(r); setSel([]); setAsk(null); reload() } catch (e) { fail(e, setErr); setAsk(null) }
  }
  return (
    <div className="users admin">
      <div className="usershead"><h1>{title}<span className="count">{d.total}</span></h1><div className="headact">{newHref && <a className="btn" href={newHref}>＋ {newLabel}</a>}<ActionsMenu selected={sel.length} items={[...acts.map((a): MenuItem => ({ id: a.id, label: a.label, danger: a.danger, disabled: !sel.length, onClick: () => (a.ask ? setAsk(a) : void run(a)) })), ...(exportHref ? [{ id: 'export', label: t('Export'), href: exportHref }] : [])]} /></div></div>
      <Notice err={err} note={note} warn={warn} />
      {filters && <div className="row">{filters(set, p, d)}</div>}
      <table className="utable">
        <thead><tr>
          <th className="ck"><input type="checkbox" aria-label={t('Select all')} checked={!!pickable.length && pickable.every((r) => sel.includes(r.id))} onChange={(e) => setSel(e.target.checked ? pickable.map((r) => r.id) : [])} /></th>
          {cols.map((c) => <th key={c.key}>{c.sort ? <button type="button" onClick={() => sort(c.sort!)}>{c.label}{d.sort === c.sort ? (d.order === 'DESC' ? ' ▾' : ' ▴') : ''}</button> : c.label}</th>)}
        </tr></thead>
        <tbody>
          {d.rows.map((r) => (
            <tr key={r.id} className={sel.includes(r.id) ? 'on' : ''}>
              <td className="ck"><input type="checkbox" disabled={!!canPick && !canPick(r)} aria-label={t('Select')} checked={sel.includes(r.id)} onChange={(e) => setSel(e.target.checked ? [...sel, r.id] : sel.filter((x) => x !== r.id))} /></td>
              {cols.map((c, i) => <td key={c.key}>{i === 0 ? (onOpen ? <button type="button" className="linkish" onClick={() => onOpen(r)}><strong>{c.cell(r)}</strong></button> : <a href={rowHref!(r)}><strong>{c.cell(r)}</strong></a>) : c.cell(r)}</td>)}
            </tr>))}
          {!d.rows.length && <tr><td colSpan={cols.length + 1} className="muted">{empty}</td></tr>}
        </tbody>
      </table>
      <div className="foot">
        <span className="muted">{t('%d selected', sel.length)}</span>
        {d.pages > 1 && (
          <span className="pager">
            <button type="button" disabled={d.page <= 1} onClick={() => set('page', String(d.page - 1))}>‹ {t('Previous')}</button>
            <span className="muted"> {t('Page %1$d of %2$d', d.page, d.pages)} </span>
            <button type="button" disabled={d.page >= d.pages} onClick={() => set('page', String(d.page + 1))}>{t('Next')} ›</button>
          </span>)}
      </div>
      {children?.(d, reload, say)}
      {ask && (
        <Dialog title={ask.label} onClose={() => setAsk(null)}>
          <p>{ask.ask}</p>
          <div className="dfoot"><button type="button" className="btn" onClick={() => setAsk(null)}>{t('Cancel')}</button><button type="button" className={'send' + (ask.danger ? ' danger' : '')} onClick={() => run(ask)}>{ask.label}</button></div>
        </Dialog>)}
    </div>
  )
}

/* the page shell for a form: title, notices, footer with save/cancel/delete */
function FormPage({ title, back, err, note, busy, onSave, saveLabel, children, onDelete, deleteLabel }: { title: string; back: string; err: string; note?: string; busy: boolean; onSave: () => void; saveLabel: string; children: React.ReactNode; onDelete?: () => void; deleteLabel?: string }) {
  return (
    <div className="users admin">
      <div className="usershead"><h1>{title}</h1></div>
      <Notice err={err} note={note} />
      <div className="kbform">
        {children}
        <div className="dfoot">
          {onDelete && <button type="button" className="btn danger" onClick={onDelete}>{deleteLabel}</button>}
          <a className="btn" href={back}>{t('Cancel')}</a>
          <button type="button" className="send" disabled={busy} onClick={onSave}>{busy ? t('Working…') : saveLabel}</button>
        </div>
      </div>
    </div>
  )
}

// the per-field errors come back with the 422; read them here so each field can show its own
async function saveWithFields(route: string, csrf: string, payload: unknown): Promise<{ ok: true; r: Res } | { ok: false; message: string; errors: Record<string, string> }> {
  const moved = await save(route, payload)
  if (moved) return moved
  const res = await fetch(`/scp/app-api.php?r=${route}`, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrf }, body: JSON.stringify(payload) })
  if (res.status === 401) throw new AuthError('Session expired')
  const b = (await res.json().catch(() => null)) as (Res & { errors?: Record<string, string> }) | null
  if (res.ok && b) return { ok: true, r: b }
  return { ok: false, message: b?.message || t('Request failed (%s)', res.status), errors: (b?.errors as Record<string, string>) ?? {} }
}
function useForm(route: string, csrf: string | undefined, back: string) {
  const [err, setErr] = useState('')
  const [fe, setFe] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  async function save(payload: unknown, then?: (r: Res) => void) {
    if (csrf === undefined) return // still loading; the Django screens use an empty one
    setBusy(true); setErr(''); setFe({})
    try {
      const o = await saveWithFields(route, csrf, payload)
      if (o.ok) { sessionStorage.setItem('adm-note', o.r.message ?? ''); if (then) then(o.r); else location.hash = back } else { setErr(o.message); setFe(o.errors); setBusy(false) }
    } catch (e) { fail(e, setErr); setBusy(false) }
  }
  return { err, fe, busy, save }
}
const takeNote = () => { const n = sessionStorage.getItem('adm-note') ?? ''; sessionStorage.removeItem('adm-note'); return n }
function useNote() { const [n] = useState(takeNote); return n }

/* ============================== AGENTS ============================== */
type AgentRow = { id: number; name: string; username: string; active: boolean; vacation: boolean; admin: boolean; deptId: number; dept: string; created: string; login: string; self: boolean }
type AgentList = ListData<AgentRow> & { depts: Opt[]; teams: Opt[]; roles: Opt[]; permGroups: Group[] }

export function AgentList() {
  const note = useNote()
  const [mode, setMode] = useState<'' | 'perms' | 'dept'>('')
  const [perms, setPerms] = useState<string[]>([])
  const [dept, setDept] = useState(0)
  const [role, setRole] = useState(0)
  const [eaves, setEaves] = useState(false)
  const [err, setErr] = useState('')
  return (
    <AdminList<AgentRow> title={t('Agents')} route="adminagents" mass="adminagentmass" newHref="#/admin/agents/new" newLabel={t('Add New Agent')} rowHref={(r) => `#/admin/agents/${r.id}`}
      empty={t('No agents found')} exportHref={EXPORTS.agents} canPick={() => true}
      cols={[
        { key: 'name', label: t('Name'), sort: 'name', cell: (r) => r.name },
        { key: 'user', label: t('Username'), sort: 'username', cell: (r) => r.username },
        { key: 'status', label: t('Status'), sort: 'status', cell: (r) => <><Bool on={r.active} yes={t('Active')} no={t('Locked')} />{r.vacation && <> <span className="muted">{t('(vacation)')}</span></>}</> },
        { key: 'dept', label: t('Department'), sort: 'dept', cell: (r) => r.dept },
        { key: 'created', label: t('Created'), sort: 'created', cell: (r) => r.created },
        { key: 'login', label: t('Last Login'), sort: 'login', cell: (r) => <span className="muted">{r.login || '—'}</span> },
      ]}
      acts={[
        { id: 'enable', label: t('Enable') },
        { id: 'disable', label: t('Disable'), ask: t('Disable the selected agents? They will not be able to sign in.'), danger: true },
        { id: 'delete', label: t('Delete'), ask: t('Delete the selected agents? This cannot be undone.'), danger: true },
      ]}
      filters={(set, p, d) => <>
        <input type="search" value={p.q ?? ''} onChange={(e) => set('q', e.target.value)} placeholder={t('Search')} aria-label={t('Search')} autoComplete="off" />
        <select aria-label={t('Department')} value={p.did ?? ''} onChange={(e) => set('did', e.target.value)}><option value="">{t('All Departments')}</option>{(d as AgentList).depts.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
        <select aria-label={t('Team')} value={p.tid ?? ''} onChange={(e) => set('tid', e.target.value)}><option value="">{t('All Teams')}</option>{(d as AgentList).teams.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
        <button type="button" className="btn" onClick={() => setMode('perms')}>{t('Reset permissions')}</button>
        <button type="button" className="btn" onClick={() => setMode('dept')}>{t('Change department')}</button>
      </>}
    >
      {(d, reload, say) => <Bulk d={d as AgentList} mode={mode} setMode={setMode} perms={perms} setPerms={setPerms} dept={dept} setDept={setDept} role={role} setRole={setRole} eaves={eaves} setEaves={setEaves} err={err} setErr={setErr} done={note} reload={reload} say={say} />}
    </AdminList>
  )
}
// "reset permissions" and "change department" need to know which rows are ticked, so they pick their own agents
function Bulk({ d, mode, setMode, perms, setPerms, dept, setDept, role, setRole, eaves, setEaves, err, setErr, done, reload, say }: {
  d: AgentList; mode: '' | 'perms' | 'dept'; setMode: (m: '' | 'perms' | 'dept') => void; perms: string[]; setPerms: (p: string[]) => void; dept: number; setDept: (n: number) => void; role: number; setRole: (n: number) => void
  eaves: boolean; setEaves: (b: boolean) => void; err: string; setErr: (m: string) => void; done: string; reload: () => void; say: (n: { message?: string; warn?: string }) => void
}) {
  const [ids, setIds] = useState<number[]>([])
  useEffect(() => { if (!mode) setIds([]) }, [mode])
  const run = async () => {
    setErr('')
    try { say(await adminSend<Res>('adminagentmass', d.csrf, mode === 'perms' ? { action: 'permissions', ids, perms } : { action: 'department', ids, dept_id: dept, role_id: role, eavesdrop: eaves })); setMode(''); reload() } catch (e) { fail(e, setErr) }
  }
  return (
    <>
      {done && <Notice note={done} />}
      {mode && (
        <Dialog title={mode === 'perms' ? t('Reset permissions') : t('Change department')} onClose={() => setMode('')}>
          {err && <p className="error" role="alert">{err}</p>}
          <p className="muted">{t('Choose the agents this applies to:')}</p>
          <div className="admpick">{d.rows.map((r) => <label className="check" key={r.id}><input type="checkbox" checked={ids.includes(r.id)} onChange={(e) => setIds(e.target.checked ? [...ids, r.id] : ids.filter((x) => x !== r.id))} /> {r.name}</label>)}</div>
          {mode === 'perms' ? <PermBoxes groups={d.permGroups} value={perms} onChange={setPerms} /> : (
            <>
              <label className="dfield"><span>{t('Primary department')}</span><Sel value={dept} onChange={setDept} opts={d.depts} none={t('Select')} /></label>
              <label className="dfield"><span>{t('Primary role')}</span><Sel value={role} onChange={setRole} opts={d.roles} none={t('Select')} /></label>
              <label className="check"><input type="checkbox" checked={eaves} onChange={(e) => setEaves(e.target.checked)} /> {t('Retain the current primary department as an extended access department')}</label>
            </>)}
          <div className="dfoot"><button type="button" className="btn" onClick={() => setMode('')}>{t('Cancel')}</button><button type="button" className="send" disabled={!ids.length || (mode === 'dept' && (!dept || !role))} onClick={run}>{t('Continue')}</button></div>
        </Dialog>)}
    </>
  )
}

type AgentForm = {
  audit?: boolean
  values: { id: number; firstname: string; lastname: string; email: string; phone: string; phone_ext: string; mobile: string; username: string; backend: string; isadmin: boolean; locked: boolean; assigned_only: boolean; onvacation: boolean; notes: string; dept_id: number; role_id: number; assign_use_pri_role: boolean; perms: string[]; access: { id: number; name: string; role: number; alerts: boolean }[]; teams: { id: number; name: string; alerts: boolean }[] }
  isNew: boolean; name: string; primaryDepts: Opt[]; allDepts: Opt[]; roles: Opt[]; teams: Opt[]; backends: { id: string; name: string }[]; canSetPassword: boolean; twofa: string | null; permGroups: Group[]; self: boolean; csrf: string
}
export function AgentPage({ id }: { id?: number }) {
  const { data, error } = useLoad<AgentForm>(() => adminGet<AgentForm>('adminagent', { id }), [id])
  const [v, setV] = useState<AgentForm['values'] | null>(null)
  const [p1, setP1] = useState('')
  const [p2, setP2] = useState('')
  const [force, setForce] = useState(false)
  const [tab, setTab] = useState('account')
  const [audit, setAudit] = useState(false)
  const [pw, setPw] = useState(false)
  const [info, setInfo] = useState('')
  const [pwErr, setPwErr] = useState('')
  const f = useForm('adminagentsave', data?.csrf, '#/admin/agents')
  useEffect(() => { if (data) setV(data.values) }, [data])
  if (!data || !v) return <Loading error={error} />
  const d = data
  const set = <K extends keyof typeof v>(k: K, x: (typeof v)[K]) => setV((c) => (c ? { ...c, [k]: x } : c))
  const text = (k: 'firstname' | 'lastname' | 'email' | 'phone' | 'phone_ext' | 'mobile' | 'username', label: string, type = 'text') => (
    <label className={'dfield' + (k === 'email' ? ' wide' : '')}><span>{label}</span><input type={type} value={v[k]} onChange={(e) => set(k, e.target.value)} /><Fe e={f.fe[k]} /></label>)
  const external = !!v.backend && v.backend !== 'local'
  const save = () => f.save({ ...v, passwd1: external ? '' : p1, passwd2: external ? '' : p2, change_passwd: !external && force })
  const usedTeams = v.teams.map((x) => x.id)
  const usedDepts = v.access.map((x) => x.id)
  async function setPass(welcome: boolean) {
    setPwErr('')
    try { const r = await adminSend<Res>('adminagentpasswd', d.csrf, { id, passwd1: p1, passwd2: p2, change_passwd: force, welcome_email: welcome }); setInfo(r.message ?? ''); setPw(false); setP1(''); setP2('') } catch (e) { fail(e, setPwErr) }
  }
  async function reset2fa() { try { if ((await django<null>('DELETE', `/agents/${id}/two-factor`)) === undefined) await adminSend('adminagentreset2fa', d.csrf, { id }); setInfo(t('Two factor authentication was reset.')); } catch (e) { fail(e, setPwErr) } }
  return (
    <FormPage title={d.isNew ? t('Add New Agent') : d.name} back="#/admin/agents" err={f.err} note={info} busy={f.busy} onSave={save} saveLabel={d.isNew ? t('Create Agent') : t('Save Changes')}>
      {(d.audit || hasAudit()) && !d.isNew && <p><button type="button" className="btn" onClick={() => setAudit(true)}>{t('View Audit Log')}</button></p>}
      {audit && d.values.id > 0 && <AuditDialog scope="staff" id={d.values.id} title={t('Audit Logs')} onClose={() => setAudit(false)} />}
      <Tabs cur={tab} onPick={setTab} tabs={[['account', t('Account')], ['access', t('Access')], ['perms', t('Permissions')], ['teams', t('Teams')]]} />
      {tab === 'account' && <>
        <h3 className="fgroup">{t('Identity')}</h3>
        {text('firstname', t('First Name'))}{text('lastname', t('Last Name'))}{text('email', t('Email Address'), 'email')}
        <h3 className="fgroup">{t('Contact')}</h3>
        {text('phone', t('Phone Number'))}{text('phone_ext', t('Extension'))}{text('mobile', t('Mobile Number'))}
        <h3 className="fgroup">{t('Sign-in')}</h3>
        {text('username', t('Username'))}
        {d.backends.length > 0 && <label className="dfield"><span>{t('Authentication Backend')}</span><select value={v.backend} onChange={(e) => set('backend', e.target.value)}><option value="">{t('Use any available backend')}</option>{d.backends.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></label>}
        {d.isNew && external ? <p className="muted">{t('This agent signs in with their directory password.')}</p> : d.isNew ? (
          <fieldset className="dfield"><legend>{t('Password')}</legend>
            <p className="muted">{t('Leave the password empty to email the agent a link to choose their own.')}</p>
            <input type="password" autoComplete="new-password" value={p1} placeholder={t('Password')} onChange={(e) => setP1(e.target.value)} /><Fe e={f.fe.passwd1} />
            <input type="password" autoComplete="new-password" value={p2} placeholder={t('Confirm password')} onChange={(e) => setP2(e.target.value)} /><Fe e={f.fe.passwd2} />
            <label className="check"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> {t('Require a password change at the next sign-in')}</label>
          </fieldset>
        ) : (
          <div className="dfield"><span>{t('Password')}</span>
            <div className="row">
              {d.canSetPassword && <button type="button" className="btn" onClick={() => setPw(true)}>{t('Set password')}</button>}
              {d.canSetPassword && <button type="button" className="btn" onClick={() => setPass(true)}>{t('Send a reset link by email')}</button>}
              {d.twofa && <button type="button" className="btn" onClick={reset2fa}>{t('Reset two factor authentication (%s)', d.twofa)}</button>}
            </div></div>)}
        <label className="dfield"><span>{t('Internal Notes')}</span><textarea rows={4} value={v.notes} onChange={(e) => set('notes', e.target.value)} /></label>
      </>}
      {tab === 'access' && <>
        <label className="dfield"><span>{t('Primary Department')}</span><Sel value={v.dept_id} onChange={(n) => set('dept_id', n)} opts={d.primaryDepts} none={t('Select')} /><Fe e={f.fe.dept_id} /></label>
        <label className="dfield"><span>{t('Primary Role')}</span><Sel value={v.role_id} onChange={(n) => set('role_id', n)} opts={d.roles} none={t('Select')} /><Fe e={f.fe.role_id} /></label>
        <label className="check"><input type="checkbox" checked={v.assign_use_pri_role} onChange={(e) => set('assign_use_pri_role', e.target.checked)} /> {t('Use the primary role for tickets assigned to this agent')}</label>
        <label className="check"><input type="checkbox" checked={v.isadmin} onChange={(e) => set('isadmin', e.target.checked)} /> {t('Administrator')}</label>
        <Fe e={f.fe.isadmin} />
        <label className="check"><input type="checkbox" checked={v.locked} onChange={(e) => set('locked', e.target.checked)} /> {t('Locked (cannot sign in)')}</label>
        <label className="check"><input type="checkbox" checked={v.assigned_only} onChange={(e) => set('assigned_only', e.target.checked)} /> {t('Limit access to tickets assigned to this agent')}</label>
        <label className="check"><input type="checkbox" checked={v.onvacation} onChange={(e) => set('onvacation', e.target.checked)} /> {t('On vacation')}</label>
        <h3>{t('Extended access')}</h3>
        <p className="muted">{t('Departments this agent can also work in, with the role used there.')}</p>
        <table className="utable"><tbody>
          {v.access.map((a, i) => (
            <tr key={a.id}><td>{a.name}</td>
              <td><Sel value={a.role} onChange={(n) => set('access', v.access.map((x, j) => (j === i ? { ...x, role: n } : x)))} opts={d.roles} none={t('Select')} /></td>
              <td><label className="check"><input type="checkbox" checked={a.alerts} onChange={(e) => set('access', v.access.map((x, j) => (j === i ? { ...x, alerts: e.target.checked } : x)))} /> {t('Alerts')}</label></td>
              <td><button type="button" className="btn danger" onClick={() => set('access', v.access.filter((_, j) => j !== i))}>{t('Remove')}</button></td></tr>))}
        </tbody></table>
        <select aria-label={t('Add a department')} value="" onChange={(e) => { const o = d.allDepts.find((x) => x.id === Number(e.target.value)); if (o) set('access', [...v.access, { id: o.id, name: o.name, role: v.role_id, alerts: true }]) }}>
          <option value="">＋ {t('Add a department')}</option>{d.allDepts.filter((o) => !usedDepts.includes(o.id) && o.id !== v.dept_id).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
      </>}
      {tab === 'perms' && <>
        <p className="muted">{t('Permissions that apply to everything this agent does, whatever the department.')}</p>
        <PermBoxes groups={d.permGroups} value={v.perms} onChange={(x) => set('perms', x)} />
      </>}
      {tab === 'teams' && <>
        <p className="muted">{t('Teams this agent belongs to.')}</p>
        <table className="utable"><tbody>
          {v.teams.map((a, i) => (
            <tr key={a.id}><td>{a.name}</td>
              <td><label className="check"><input type="checkbox" checked={a.alerts} onChange={(e) => set('teams', v.teams.map((x, j) => (j === i ? { ...x, alerts: e.target.checked } : x)))} /> {t('Alerts')}</label></td>
              <td><button type="button" className="btn danger" onClick={() => set('teams', v.teams.filter((_, j) => j !== i))}>{t('Remove')}</button></td></tr>))}
        </tbody></table>
        <select aria-label={t('Add a team')} value="" onChange={(e) => { const o = d.teams.find((x) => x.id === Number(e.target.value)); if (o) set('teams', [...v.teams, { id: o.id, name: o.name, alerts: true }]) }}>
          <option value="">＋ {t('Add a team')}</option>{d.teams.filter((o) => !usedTeams.includes(o.id)).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
      </>}
      {pw && (
        <Dialog title={t('Set password')} onClose={() => setPw(false)}>
          {pwErr && <p className="error" role="alert">{pwErr}</p>}
          <input type="password" autoComplete="new-password" value={p1} placeholder={t('New password')} onChange={(e) => setP1(e.target.value)} />
          <input type="password" autoComplete="new-password" value={p2} placeholder={t('Confirm password')} onChange={(e) => setP2(e.target.value)} />
          <label className="check"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> {t('Require a password change at the next sign-in')}</label>
          <div className="dfoot"><button type="button" className="btn" onClick={() => setPw(false)}>{t('Cancel')}</button><button type="button" className="send" disabled={!p1} onClick={() => setPass(false)}>{t('Set password')}</button></div>
        </Dialog>)}
    </FormPage>
  )
}

/* ============================== TEAMS ============================== */
type TeamRow = { id: number; name: string; active: boolean; members: number; leadId: number; lead: string; created: string; updated: string }
export function TeamList() {
  const note = useNote()
  return (
    <AdminList<TeamRow> title={t('Teams')} route="adminteams" mass="adminteammass" newHref="#/admin/teams/new" newLabel={t('Add New Team')} rowHref={(r) => `#/admin/teams/${r.id}`} empty={t('No teams found')}
      cols={[
        { key: 'name', label: t('Name'), sort: 'name', cell: (r) => r.name },
        { key: 'status', label: t('Status'), sort: 'status', cell: (r) => <Bool on={r.active} yes={t('Enabled')} no={t('Disabled')} /> },
        { key: 'members', label: t('Members'), sort: 'members', cell: (r) => r.members },
        { key: 'lead', label: t('Team Lead'), sort: 'lead', cell: (r) => r.lead || '—' },
        { key: 'created', label: t('Created'), sort: 'created', cell: (r) => r.created },
        { key: 'updated', label: t('Last Updated'), sort: 'updated', cell: (r) => r.updated },
      ]}
      acts={[{ id: 'enable', label: t('Enable') }, { id: 'disable', label: t('Disable'), danger: true, ask: t('Disable the selected teams?') }, { id: 'delete', label: t('Delete'), danger: true, ask: t('Delete the selected teams? This cannot be undone.') }]}
    >{() => (note ? <Notice note={note} /> : null)}</AdminList>
  )
}
type TeamForm = { isNew: boolean; values: { id: number; name: string; isenabled: boolean; lead_id: number; noalerts: boolean; notes: string; members: { id: number; name: string; alerts: boolean }[] }; agents: Opt[]; csrf: string }
export function TeamPage({ id }: { id?: number }) {
  const { data, error } = useLoad<TeamForm>(() => adminGet<TeamForm>('adminteam', { id }), [id])
  const [v, setV] = useState<TeamForm['values'] | null>(null)
  const f = useForm('adminteamsave', data?.csrf, '#/admin/teams')
  useEffect(() => { if (data) setV(data.values) }, [data])
  if (!data || !v) return <Loading error={error} />
  const d = data
  const set = <K extends keyof typeof v>(k: K, x: (typeof v)[K]) => setV((c) => (c ? { ...c, [k]: x } : c))
  return (
    <FormPage title={d.isNew ? t('Add New Team') : v.name} back="#/admin/teams" err={f.err} busy={f.busy} onSave={() => f.save(v)} saveLabel={d.isNew ? t('Create Team') : t('Save Changes')}>
      <label className="dfield"><span>{t('Team Name')}</span><input type="text" value={v.name} onChange={(e) => set('name', e.target.value)} /><Fe e={f.fe.name} /></label>
      <label className="check"><input type="checkbox" checked={v.isenabled} onChange={(e) => set('isenabled', e.target.checked)} /> {t('Enabled')}</label>
      <label className="check"><input type="checkbox" checked={v.noalerts} onChange={(e) => set('noalerts', e.target.checked)} /> {t('Do not send alerts to the team as a whole (only to its members)')}</label>
      <label className="dfield"><span>{t('Team Lead')}</span><Sel value={v.lead_id} onChange={(n) => set('lead_id', n)} opts={d.agents} none={t('None')} /><Fe e={f.fe.lead_id} /></label>
      <h3>{t('Team Members')}</h3>
      <table className="utable"><tbody>
        {v.members.map((a, i) => (
          <tr key={a.id}><td>{a.name}</td>
            <td><label className="check"><input type="checkbox" checked={a.alerts} onChange={(e) => set('members', v.members.map((x, j) => (j === i ? { ...x, alerts: e.target.checked } : x)))} /> {t('Alerts')}</label></td>
            <td><button type="button" className="btn danger" onClick={() => setV({ ...v, members: v.members.filter((_, j) => j !== i), lead_id: v.lead_id === a.id ? 0 : v.lead_id })}>{t('Remove')}</button></td></tr>))}
        {!v.members.length && <tr><td className="muted">{t('Team does not have any members')}</td></tr>}
      </tbody></table>
      <select aria-label={t('Add an agent')} value="" onChange={(e) => { const o = d.agents.find((x) => x.id === Number(e.target.value)); if (o) set('members', [...v.members, { id: o.id, name: o.name, alerts: true }]) }}>
        <option value="">＋ {t('Add an agent')}</option>{d.agents.filter((o) => !v.members.some((m) => m.id === o.id)).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
      </select>
      <label className="dfield"><span>{t('Internal Notes')}</span><textarea rows={4} value={v.notes} onChange={(e) => set('notes', e.target.value)} /></label>
      {!d.isNew && id && <Translations kind="team" id={id} />}
    </FormPage>
  )
}

/* ============================== ROLES ============================== */
type RoleRow = { id: number; name: string; active: boolean; created: string; updated: string; deletable: boolean }
export function RoleList() {
  const note = useNote()
  return (
    <AdminList<RoleRow> title={t('Roles')} route="adminroles" mass="adminrolemass" newHref="#/admin/roles/new" newLabel={t('Add New Role')} rowHref={(r) => `#/admin/roles/${r.id}`} empty={t('No roles found')}
      cols={[
        { key: 'name', label: t('Name'), cell: (r) => r.name },
        { key: 'status', label: t('Status'), cell: (r) => <Bool on={r.active} yes={t('Enabled')} no={t('Disabled')} /> },
        { key: 'created', label: t('Created'), cell: (r) => r.created },
        { key: 'updated', label: t('Last Updated'), cell: (r) => r.updated },
      ]}
      acts={[{ id: 'enable', label: t('Enable') }, { id: 'disable', label: t('Disable'), danger: true, ask: t('Disable the selected roles?') }, { id: 'delete', label: t('Delete'), danger: true, ask: t('Delete the selected roles? Roles that are in use cannot be deleted.') }]}
    >{() => (note ? <Notice note={note} /> : null)}</AdminList>
  )
}
type RoleForm = { isNew: boolean; values: { id: number; name: string; notes: string; perms: string[] }; permGroups: Group[]; csrf: string }
export function RolePage({ id }: { id?: number }) {
  const { data, error } = useLoad<RoleForm>(() => adminGet<RoleForm>('adminrole', { id }), [id])
  const [v, setV] = useState<RoleForm['values'] | null>(null)
  const f = useForm('adminrolesave', data?.csrf, '#/admin/roles')
  useEffect(() => { if (data) setV(data.values) }, [data])
  if (!data || !v) return <Loading error={error} />
  return (
    <FormPage title={data.isNew ? t('Add New Role') : v.name} back="#/admin/roles" err={f.err} busy={f.busy} onSave={() => f.save(v)} saveLabel={data.isNew ? t('Create Role') : t('Save Changes')}>
      <label className="dfield"><span>{t('Name')}</span><input type="text" value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /><Fe e={f.fe.name} /></label>
      <p className="muted">{t('What agents with this role may do in a department.')}</p>
      <PermBoxes groups={data.permGroups} value={v.perms} onChange={(x) => setV({ ...v, perms: x })} />
      <Fe e={f.fe.perms} />
      <label className="dfield"><span>{t('Internal Notes')}</span><textarea rows={4} value={v.notes} onChange={(e) => setV({ ...v, notes: e.target.value })} /></label>
    </FormPage>
  )
}

/* ============================ DEPARTMENTS ============================ */
type DeptRow = { id: number; name: string; status: string; active: boolean; public: boolean; members: number; email: string; manager: string; created: string; default: boolean }
export function DeptList() {
  const note = useNote()
  return (
    <AdminList<DeptRow> title={t('Departments')} route="admindepts" mass="admindeptmass" newHref="#/admin/departments/new" newLabel={t('Add New Department')} rowHref={(r) => `#/admin/departments/${r.id}`} empty={t('No departments found')} canPick={(r) => !r.default}
      cols={[
        { key: 'name', label: t('Name'), sort: 'name', cell: (r) => r.name },
        { key: 'status', label: t('Status'), sort: 'status', cell: (r) => <Bool on={r.active} yes={r.status} no={r.status} /> },
        { key: 'type', label: t('Type'), sort: 'type', cell: (r) => (r.public ? t('Public') : t('Private')) },
        { key: 'members', label: t('Members'), sort: 'members', cell: (r) => r.members },
        { key: 'email', label: t('Email Address'), sort: 'email', cell: (r) => r.email || '—' },
        { key: 'manager', label: t('Manager'), sort: 'manager', cell: (r) => r.manager || '—' },
        { key: 'created', label: t('Created'), sort: 'created', cell: (r) => r.created },
      ]}
      acts={[
        { id: 'make_public', label: t('Make public') }, { id: 'make_private', label: t('Make private') }, { id: 'enable', label: t('Enable') },
        { id: 'disable', label: t('Disable'), danger: true, ask: t('Disable the selected departments?') }, { id: 'archive', label: t('Archive'), danger: true, ask: t('Archive the selected departments?') },
        { id: 'delete', label: t('Delete'), danger: true, ask: t('Delete the selected departments? Departments with agents cannot be deleted.') },
      ]}
    >{() => (note ? <Notice note={note} /> : null)}</AdminList>
  )
}
type DeptForm = {
  isNew: boolean; parents: Opt[]; slas: Opt[]; schedules: Opt[]; agents: Opt[]; emails: Opt[]; templates: Opt[]; roles: Opt[]; groupModes: Opt[]; csrf: string
  values: { id: number; name: string; pid: number; status: string; ispublic: boolean; sla_id: number; schedule_id: number; manager_id: number; assignment_flag: string; disable_auto_claim: boolean; disable_reopen_auto_assign: boolean; email_id: number; tpl_id: number; ticket_auto_response: boolean; message_auto_response: boolean; autoresp_email_id: number; group_membership: number; signature: string; members: { id: number; name: string; role: number; alerts: boolean; primary: boolean }[]; isDefault: boolean }
}
export function DeptPage({ id }: { id?: number }) {
  const { data, error } = useLoad<DeptForm>(() => adminGet<DeptForm>('admindept', { id }), [id])
  const [v, setV] = useState<DeptForm['values'] | null>(null)
  const [tab, setTab] = useState('settings')
  const f = useForm('admindeptsave', data?.csrf, '#/admin/departments')
  useEffect(() => { if (data) setV(data.values) }, [data])
  if (!data || !v) return <Loading error={error} />
  const d = data
  const set = <K extends keyof typeof v>(k: K, x: (typeof v)[K]) => setV((c) => (c ? { ...c, [k]: x } : c))
  const extended = v.members.filter((m) => !m.primary)
  const upd = (aid: number, patch: Partial<{ role: number; alerts: boolean }>) => set('members', v.members.map((m) => (m.id === aid ? { ...m, ...patch } : m)))
  return (
    <FormPage title={d.isNew ? t('Add New Department') : v.name} back="#/admin/departments" err={f.err} busy={f.busy} onSave={() => f.save({ ...v, members: extended })} saveLabel={d.isNew ? t('Create Department') : t('Save Changes')}>
      <Tabs cur={tab} onPick={setTab} tabs={[['settings', t('Settings')], ['access', t('Access')], ['email', t('Alerts and Email')]]} />
      {tab === 'settings' && <>
        <label className="dfield"><span>{t('Name')}</span><input type="text" value={v.name} onChange={(e) => set('name', e.target.value)} /><Fe e={f.fe.name} /></label>
        <label className="dfield"><span>{t('Parent Department')}</span><Sel value={v.pid} onChange={(n) => set('pid', n)} opts={d.parents} none={t('Top-Level Department')} /><Fe e={f.fe.pid} /></label>
        <label className="dfield"><span>{t('Status')}</span><select value={v.status} onChange={(e) => set('status', e.target.value)}><option value="active">{t('Active')}</option><option value="disabled">{t('Disabled')}</option><option value="archived">{t('Archived')}</option></select><Fe e={f.fe.status} /></label>
        <label className="check"><input type="checkbox" checked={v.ispublic} onChange={(e) => set('ispublic', e.target.checked)} /> {t('Public (shown to users when they open a ticket)')}</label><Fe e={f.fe.ispublic} />
        <label className="dfield"><span>{t('SLA Plan')}</span><Sel value={v.sla_id} onChange={(n) => set('sla_id', n)} opts={d.slas} none={t('System Default')} /></label>
        <label className="dfield"><span>{t('Schedule')}</span><Sel value={v.schedule_id} onChange={(n) => set('schedule_id', n)} opts={d.schedules} none={t('System Default')} /></label>
        <label className="dfield"><span>{t('Manager')}</span><Sel value={v.manager_id} onChange={(n) => set('manager_id', n)} opts={d.agents} none={t('None')} /><Fe e={f.fe.manager_id} /></label>
        <label className="dfield"><span>{t('Ticket Assignment')}</span>
          <select value={v.assignment_flag} onChange={(e) => set('assignment_flag', e.target.value)}>
            <option value="all">{t('Assign tickets to any agent')}</option><option value="members">{t('Restrict assignment to department members')}</option><option value="primary">{t('Restrict assignment to primary department members')}</option>
          </select></label>
        <label className="check"><input type="checkbox" checked={v.disable_auto_claim} onChange={(e) => set('disable_auto_claim', e.target.checked)} /> {t('Disable auto claim on response')}</label>
        <label className="check"><input type="checkbox" checked={v.disable_reopen_auto_assign} onChange={(e) => set('disable_reopen_auto_assign', e.target.checked)} /> {t('Disable auto assignment on reopen')}</label>
        <label className="dfield"><span>{t('Department Signature')}</span><textarea rows={4} value={v.signature} onChange={(e) => set('signature', e.target.value)} /></label>
        {!d.isNew && id && <Translations kind="department" id={id} />}
      </>}
      {tab === 'access' && <>
        <h3>{t('Primary members')}</h3>
        <ul className="muted">{v.members.filter((m) => m.primary).map((m) => <li key={m.id}>{m.name}</li>)}{!v.members.some((m) => m.primary) && <li>{t('Department does not have primary members')}</li>}</ul>
        <h3>{t('Extended access')}</h3>
        <table className="utable"><tbody>
          {extended.map((a) => (
            <tr key={a.id}><td>{a.name}</td>
              <td><Sel value={a.role} onChange={(n) => upd(a.id, { role: n })} opts={d.roles} none={t('Select')} /></td>
              <td><label className="check"><input type="checkbox" checked={a.alerts} onChange={(e) => upd(a.id, { alerts: e.target.checked })} /> {t('Alerts')}</label></td>
              <td><button type="button" className="btn danger" onClick={() => set('members', v.members.filter((m) => m.id !== a.id))}>{t('Remove')}</button></td></tr>))}
        </tbody></table>
        <select aria-label={t('Add an agent')} value="" onChange={(e) => { const o = d.agents.find((x) => x.id === Number(e.target.value)); if (o) set('members', [...v.members, { id: o.id, name: o.name, role: 0, alerts: true, primary: false }]) }}>
          <option value="">＋ {t('Add an agent')}</option>{d.agents.filter((o) => !v.members.some((m) => m.id === o.id)).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
        <Fe e={f.fe.members} />
      </>}
      {tab === 'email' && <>
        <label className="dfield"><span>{t('Outgoing Email')}</span><Sel value={v.email_id} onChange={(n) => set('email_id', n)} opts={d.emails} none={t('System Default')} /></label>
        <label className="dfield"><span>{t('Template Set')}</span><Sel value={v.tpl_id} onChange={(n) => set('tpl_id', n)} opts={d.templates} none={t('System Default')} /></label>
        <label className="check"><input type="checkbox" checked={v.ticket_auto_response} onChange={(e) => set('ticket_auto_response', e.target.checked)} /> {t('Send an auto-response when a new ticket is opened')}</label>
        <label className="check"><input type="checkbox" checked={v.message_auto_response} onChange={(e) => set('message_auto_response', e.target.checked)} /> {t('Send an auto-response when a new message is added')}</label>
        <label className="dfield"><span>{t('Auto-response Email')}</span><Sel value={v.autoresp_email_id} onChange={(n) => set('autoresp_email_id', n)} opts={d.emails} none={t('Department Email')} /></label>
        <label className="dfield"><span>{t('Recipients of alerts and notices')}</span><Sel value={v.group_membership} onChange={(n) => set('group_membership', n)} opts={d.groupModes} /></label>
      </>}
    </FormPage>
  )
}

/* ============================== DASHBOARD: SYSTEM LOGS AND INFORMATION ============================== */
type LogRow = { id: number; title: string; type: string; date: string; ip: string }
export function LogList() {
  const [open, setOpen] = useState<number | null>(null)
  const { data, error } = useLoad<{ title: string; text: string; type: string; date: string; ip: string }>(() => (open ? adminGet('adminlog', { id: open }) : Promise.resolve(null as never)), [open])
  return (
    <>
      <AdminList<LogRow> title={t('System Logs')} route="adminlogs" mass="adminlogmass" empty={t('No logs found')} onOpen={(r) => setOpen(r.id)}
        cols={[
          { key: 'title', label: t('Log Title'), sort: 'title', cell: (r) => r.title },
          { key: 'type', label: t('Log Type'), sort: 'type', cell: (r) => r.type },
          { key: 'date', label: t('Log Date'), sort: 'date', cell: (r) => r.date },
          { key: 'ip', label: t('IP Address'), sort: 'ip', cell: (r) => r.ip },
        ]}
        acts={[{ id: 'delete', label: t('Delete Selected Entries'), danger: true, ask: t('Delete the selected log entries? This cannot be undone.') }]}
        filters={(set, p, d) => (
          <>
            <label>{t('Between')}: <input type="date" aria-label={t('From')} value={p.startDate ?? ''} onChange={(e) => set('startDate', e.target.value)} /> <input type="date" aria-label={t('To')} value={p.endDate ?? ''} onChange={(e) => set('endDate', e.target.value)} /></label>
            <label>{t('Log Level')}: <select value={p.type ?? ''} onChange={(e) => set('type', e.target.value)}><option value="">{t('All')}</option>{((d as unknown as { types: { id: string; name: string }[] }).types ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
          </>)}
      />
      {open && (
        <Dialog title={data?.title ?? t('System Logs')} onClose={() => setOpen(null)}>
          {!data ? (error ? <p className="muted">{error}</p> : <SkPage />) : <>
            <p style={{ whiteSpace: 'pre-line' }}>{data.text}</p>
            <p className="muted"><strong>{t('Log Date')}:</strong> {data.date} · <strong>{t('IP Address')}:</strong> {data.ip}</p>
          </>}
          <div className="dfoot"><button type="button" className="btn" onClick={() => setOpen(null)}>{t('Close')}</button></div>
        </Dialog>)}
    </>
  )
}

type SysInfo = {
  csrf: string; server: [string, string][]; osticketLatest: string; osticketUpToDate: boolean; upgrade: string; helpdesk: { version: string; latest: string; available: boolean; checked: string; error: string }
  extensions: { name: string; desc: string; ok: boolean }[]; settings: [string, boolean, string][]; database: [string, string][]
  languages: { code: string; name: string; language: string; path: string; version: string; forVersion: string; built: string }[]; audit: boolean
}
export function SystemInfo() {
  const { data, error, reload } = useLoad<SysInfo>(() => adminGet<SysInfo>('adminsystem'), [])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  if (!data) return <Loading error={error} />
  const check = async () => { setBusy(true); setErr(''); try { await adminSend('adminsystemcheck', data.csrf, {}); reload() } catch (e) { fail(e, setErr) } setBusy(false) }
  const mark = (ok: boolean) => <span className={ok ? 'ok' : 'err'} aria-label={ok ? t('Yes') : t('No')}>{ok ? '✓' : '⚠'}</span>
  const hd = data.helpdesk
  const block = (title: string, rows: React.ReactNode) => <><thead><tr><th colSpan={2}>{title}</th></tr></thead><tbody>{rows}</tbody></>
  return (
    <div className="users admin">
      <div className="usershead"><h1>{t('About this osTicket Installation')}</h1></div>
      <Notice err={err} />
      <table className="utable">
        {block(t('Server Information'), <>
          {data.upgrade ? <tr><td>{data.server[0]![0]}</td><td>{data.server[0]![1]}{data.osticketUpToDate ? <> — <span className="ok">✓ {t('Up to date')}</span></> : <> <a className="btn" href={data.upgrade}>{t('Upgrade')}</a>{data.osticketLatest && <strong> — {t('%s is available', data.osticketLatest)}</strong>}</>}{!data.osticketLatest && <strong> — {t('This osTicket version is no longer supported. Please consider upgrading')}</strong>}</td></tr> : <tr><td>{data.server[0]![0]}</td><td>{data.server[0]![1]}</td></tr>}
          <tr><td>{t('Helpdesk Version')}</td><td><strong>{hd.version}</strong>{hd.latest && <> · {t('Latest release: %s', hd.latest)} {hd.available ? <span className="badge warn">{t('Update available')}</span> : <span className="badge ok">{t('Up to date')}</span>}</>}{' '}
            <button type="button" className="btn" disabled={busy} onClick={check}>{busy ? t('Working…') : t('Check now')}</button>
            {hd.checked && <div className="muted">{t('Last checked %s', hd.checked)}{hd.error && <> · <span className="err">{hd.error}</span></>}</div>}</td></tr>
          {data.server.slice(1).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}
        </>)}
        {data.extensions.length > 0 && block(t('PHP Extensions'), data.extensions.map((x) => <tr key={x.name}><td>{x.name}</td><td>{mark(x.ok)} {x.desc}</td></tr>))}
        {data.settings.length > 0 && block(t('PHP Settings'), data.settings.map(([k, ok, note]) => <tr key={k}><td><code>{k}</code></td><td>{mark(ok)} <span className="muted">{note}</span></td></tr>))}
        {block(t('Database Information and Usage'), data.database.map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>))}
      </table>
      <h2>{t('Installed Language Packs')} <span className="muted">({data.languages.length})</span></h2>
      <ul className="langpacks">
        {data.languages.map((l) => {
          // "Ελληνικά (Greek)": the own name first, the English one under it
          const [, own, english] = l.name.match(/^(.*?)\s*\((.*)\)$/) ?? [null, l.name, '']
          return (
            <li key={l.code} title={l.path}>
              <span className="lp-name"><strong>{own}</strong>{english && <span>{english}</span>}</span>
              <code>{l.code}</code>
              {l.version && <small>{t('Version')}: {l.version}, {t('for version %s', l.forVersion)} · {t('Built')}: {l.built}</small>}
            </li>)
        })}
      </ul>
    </div>
  )
}

export { AdminList, FormPage, Notice, Fe, Loading, useLoad, useForm, useNote, Tabs }
