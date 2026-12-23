import { useEffect, useRef, useState } from 'react'
import { AuthError, addUser, fetchOrgs, fetchUsers, importFromDirectory, importUsers, searchDirectory, type DirectoryPeople, userAction, usersExportUrl, type UserAction, type UserList } from './api'
import { Dialog } from './Actions'
import { t, tn } from './i18n'
import { SkRows } from './Skeleton'

type Dlg = null | 'add' | 'import' | 'org' | UserAction

function AddUser({ csrf, onDone, onClose }: { csrf: string; onDone: (name: string) => void; onClose: () => void }) {
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [phone, setPhone] = useState('')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function go(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try { const r = await addUser(csrf, { name, email, phone, notes }); onDone(r.name) } catch (x) {
      if (x instanceof AuthError) location.href = '/scp/login.php'
      else setError(x instanceof Error ? x.message : t('Something went wrong'))
      setBusy(false)
    }
  }
  return (
    <Dialog title={t('Add User')} onClose={onClose}>
      <form onSubmit={go}>
        <label className="dfield"><span>{t('Email Address')}</span><input type="email" autoFocus required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label className="dfield"><span>{t('Full Name')}</span><input type="text" required value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="dfield"><span>{t('Phone Number')}</span><input type="text" value={phone} onChange={(e) => setPhone(e.target.value)} /></label>
        <label className="dfield"><span>{t('Internal Notes')}</span><textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} /></label>
        {error && <div className="state err" role="alert">{error}</div>}
        <div className="dfoot">
          <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
          <button type="submit" className="send" disabled={busy}>{busy ? t('Working…') : t('Add User')}</button>
        </div>
      </form>
    </Dialog>
  )
}

function ImportUsers({ csrf, onDone, onClose }: { csrf: string; onDone: (n: number) => void; onClose: () => void }) {
  const [pasted, setPasted] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function go() {
    setBusy(true)
    setError('')
    try { onDone(await importUsers(csrf, pasted, file)) } catch (x) {
      if (x instanceof AuthError) location.href = '/scp/login.php'
      else setError(x instanceof Error ? x.message : t('Something went wrong'))
      setBusy(false)
    }
  }
  return (
    <Dialog title={t('Import Users')} onClose={onClose}>
      <label className="dfield"><span>{t('Paste one user per line: name, email')}</span>
        <textarea rows={5} autoFocus value={pasted} onChange={(e) => setPasted(e.target.value)} placeholder={'Maria Papadopoulou, maria@example.com'} />
      </label>
      <label className="dfield"><span>{t('or upload a CSV file')}</span>
        <input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </label>
      <FromDirectory onDone={() => onDone(1)} />
      {error && <div className="state err" role="alert">{error}</div>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || (!pasted.trim() && !file)} onClick={go}>{busy ? t('Working…') : t('Import')}</button>
      </div>
    </Dialog>
  )
}

// search the LDAP directory and import one person at a time; shows nothing when no directory is set up
function FromDirectory({ onDone }: { onDone: () => void }) {
  const [q, setQ] = useState('')
  const [data, setData] = useState<DirectoryPeople | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const fail = (x: unknown) => setError(x instanceof Error ? x.message : t('Something went wrong'))
  useEffect(() => {
    const wait = setTimeout(() => { searchDirectory(q.trim()).then((d) => setData(d ?? null)).catch(fail) }, 300)
    return () => clearTimeout(wait)
  }, [q])
  async function add(email: string) {
    setBusy(true); setError('')
    try { await importFromDirectory(email); onDone() } catch (x) { fail(x); setBusy(false) }
  }
  if (!data?.available) return null
  return (
    <div className="dfield">
      <label><span>{t('or find a user in the directory')}</span>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t('At least 3 characters')} />
      </label>
      {data.results.map((p) => (
        <span key={p.email} className="row">
          <span>{p.name} · {p.email}</span>
          <span className="spacer" />
          {p.exists ? <span className="muted">{t('Already a user')}</span> : <button type="button" className="link" disabled={busy} onClick={() => add(p.email)}>{t('Import')}</button>}
        </span>
      ))}
      {error && <span className="error" role="alert">{error}</span>}
    </div>
  )
}

function OrgPick({ onPick, onClose }: { onPick: (id: number) => void; onClose: () => void }) {
  const [orgs, setOrgs] = useState<{ id: number; name: string }[] | null>(null)
  const [id, setId] = useState(0)
  useEffect(() => { fetchOrgs().then((o) => { setOrgs(o); setId(o[0]?.id ?? 0) }).catch(() => setOrgs([])) }, [])
  return (
    <Dialog title={t('Add to Organization')} onClose={onClose}>
      {orgs && orgs.length === 0 && <p className="muted">{t('There are no organizations yet')}</p>}
      {orgs && orgs.length > 0 && (
        <label className="dfield"><span>{t('Organization')}</span>
          <select value={id} onChange={(e) => setId(Number(e.target.value))}>{orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
        </label>
      )}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={!id} onClick={() => onPick(id)}>{t('Add to Organization')}</button>
      </div>
    </Dialog>
  )
}

function Confirm({ action, count, onGo, onClose }: { action: UserAction; count: number; onGo: (deleteTickets: boolean) => void; onClose: () => void }) {
  const [del, setDel] = useState(false)
  const text = (): [string, string] => {
    switch (action) {
      case 'delete': return [t('Delete'), t('Are you sure you want to DELETE the selected users? This cannot be undone.')]
      case 'reset': return [t('Send Password Reset Email'), t('Send a password reset e-mail to the selected users who have an account?')]
      case 'register': return [t('Register'), t('Register the selected users and send them an account activation e-mail?')]
      case 'lock': return [t('Lock'), t('Lock the accounts of the selected users?')]
      default: return [t('Unlock'), t('Unlock the accounts of the selected users?')]
    }
  }
  const [title, body] = text()
  return (
    <Dialog title={title} onClose={onClose}>
      <p>{body} <small className="muted">({count})</small></p>
      {action === 'delete' && <label className="dcheck"><input type="checkbox" checked={del} onChange={(e) => setDel(e.target.checked)} /> {t('Also delete all tickets of these users')}</label>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className={'send' + (action === 'delete' ? ' danger' : '')} onClick={() => onGo(del)}>{title}</button>
      </div>
    </Dialog>
  )
}

const SORTS: { key: string; label: () => string }[] = [
  { key: 'name', label: () => t('Name') },
  { key: 'status', label: () => t('Status') },
  { key: 'create', label: () => t('Created') },
  { key: 'update', label: () => t('Updated') },
]

export default function Users() {
  const [q, setQ] = useState('')
  const [applied, setApplied] = useState('')
  const [sort, setSort] = useState('name')
  const [dir, setDir] = useState('asc')
  const [page, setPage] = useState(1)
  const [data, setData] = useState<UserList | null>(null)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [picked, setPicked] = useState<number[]>([])
  const [menu, setMenu] = useState(false)
  const [dlg, setDlg] = useState<Dlg>(null)
  const [reload, setReload] = useState(0)
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let live = true
    fetchUsers({ q: applied, page, sort, dir })
      .then((d) => { if (live) { setData(d); setError('') } })
      .catch((e) => { if (e instanceof AuthError) location.href = '/scp/login.php'; else if (live) setError(e instanceof Error ? e.message : t('Something went wrong')) })
    return () => { live = false }
  }, [applied, page, sort, dir, reload])

  useEffect(() => {
    if (!menu) return
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setMenu(false) }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [menu])

  const rows = data?.rows ?? []
  const pages = data ? Math.max(1, Math.ceil(data.total / data.pageSize)) : 1
  const can = data?.can

  function sortBy(key: string) {
    if (key === sort) setDir(dir === 'asc' ? 'desc' : 'asc')
    else { setSort(key); setDir('asc') }
    setPage(1)
  }

  async function run(action: UserAction, extra: { orgId?: number; deleteTickets?: boolean } = {}) {
    if (!data) return
    setDlg(null)
    setError('')
    try {
      const r = await userAction(data.csrf, action, picked, extra)
      setNote(r.failed ? t('Not all selected items were updated') : t('Successfully managed selected end users'))
      setPicked([])
      setReload((n) => n + 1)
    } catch (e) {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    }
  }

  const ask = (a: UserAction) => { setMenu(false); if (picked.length) setDlg(a) }
  const none = picked.length === 0
  const allOn = rows.length > 0 && rows.every((r) => picked.includes(r.id))

  return (
    <div className="users">
      <form className="usersearch" role="search" onSubmit={(e) => { e.preventDefault(); setApplied(q.trim()); setPage(1) }}>
        <input type="text" value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off" placeholder={t('Search users by name, e-mail, phone or organization')} aria-label={t('Search')} />
        <button type="submit" className="send">{t('Search')}</button>
        {applied && <button type="button" className="btn" onClick={() => { setQ(''); setApplied(''); setPage(1) }}>{t('Clear search')}</button>}
      </form>

      <div className="usershead">
        <h1>{t('User Directory')}{data && <span className="count">({data.total})</span>}</h1>
        <div className="toolbar">
          {can?.create && <button className="btn" onClick={() => setDlg('add')}>＋ {t('Add User')}</button>}
          {can?.create && <button className="btn" onClick={() => setDlg('import')}>⇪ {t('Import')}</button>}
          <div className="menu" ref={root}>
            <button className="btn" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>{t('More')} ▾{picked.length > 0 && <span className="count"> {picked.length}</span>}</button>
            {menu && (
              <div className="pop right" role="menu">
                {can?.edit && <button role="menuitem" disabled={none} onClick={() => { setMenu(false); setDlg('org') }}>{t('Add to Organization')}…</button>}
                {can?.registration && <button role="menuitem" disabled={none} onClick={() => ask('reset')}>{t('Send Password Reset Email')}</button>}
                {can?.registration && can.manage && <button role="menuitem" disabled={none} onClick={() => ask('register')}>{t('Register')}</button>}
                {can?.registration && can.manage && <button role="menuitem" disabled={none} onClick={() => ask('lock')}>{t('Lock')}</button>}
                {can?.registration && can.manage && <button role="menuitem" disabled={none} onClick={() => ask('unlock')}>{t('Unlock')}</button>}
                {can?.delete && <button role="menuitem" className="danger" disabled={none} onClick={() => ask('delete')}>{t('Delete')}…</button>}
                {none && <small className="muted hint">{t('Select users first')}</small>}
              </div>
            )}
          </div>
        </div>
      </div>

      {note && <div className="state ok" role="status">{note} <button className="link-btn" onClick={() => setNote('')} aria-label={t('Close')}>✕</button></div>}
      {error && <div className="state err" role="alert">{error}</div>}

      <table className="utable">
        <thead>
          <tr>
            <th className="ck"><input type="checkbox" aria-label={t('Select all')} checked={allOn} onChange={() => setPicked(allOn ? [] : rows.map((r) => r.id))} /></th>
            {SORTS.map((c) => (
              <th key={c.key} aria-sort={sort === c.key ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}>
                <button onClick={() => sortBy(c.key)}>{c.label()} <span aria-hidden="true">{sort === c.key ? (dir === 'asc' ? '▲' : '▼') : '↕'}</span></button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className={picked.includes(r.id) ? 'on' : ''}>
              <td className="ck"><input type="checkbox" aria-label={r.name} checked={picked.includes(r.id)} onChange={() => setPicked(picked.includes(r.id) ? picked.filter((i) => i !== r.id) : [...picked, r.id])} /></td>
              <td>
                <a href={`#/users/user/${r.id}`}>{r.name}</a>
                <small className="muted"> {r.email}</small>
                {r.tickets > 0 && <span className="tcount" title={t('Tickets')}>📄 {r.tickets}</span>}
              </td>
              <td>{r.locked ? <span className="badge overdue">{r.status}</span> : r.status}</td>
              <td>{r.created}</td>
              <td>{r.updated}</td>
            </tr>
          ))}
          {data && rows.length === 0 && <tr><td colSpan={5} className="muted empty-row">{t('No users found!')}</td></tr>}
          {!data && !error && <SkRows cols={5} />}
        </tbody>
      </table>

      {data && data.total > 0 && (
        <div className="foot">
          <span>
            {t('Select')}: <button className="link-btn" onClick={() => setPicked(rows.map((r) => r.id))}>{t('All')}</button>
            <button className="link-btn" onClick={() => setPicked([])}>{t('None')}</button>
            <button className="link-btn" onClick={() => setPicked(rows.map((r) => r.id).filter((i) => !picked.includes(i)))}>{t('Toggle')}</button>
            <a className="export" href={usersExportUrl(applied)}>{t('Export')}</a>
          </span>
          <span className="pager">
            {t('%1$s–%2$s of %3$s', (data.page - 1) * data.pageSize + 1, Math.min(data.total, data.page * data.pageSize), data.total)}
            <button disabled={page <= 1} onClick={() => setPage(page - 1)}>{t('Previous')}</button>
            <button disabled={page >= pages} onClick={() => setPage(page + 1)}>{t('Next')}</button>
          </span>
        </div>
      )}

      {dlg === 'add' && data && <AddUser csrf={data.csrf} onClose={() => setDlg(null)} onDone={(n) => { setDlg(null); setNote(t('Successfully added %s.', n)); setReload((x) => x + 1) }} />}
      {dlg === 'import' && data && <ImportUsers csrf={data.csrf} onClose={() => setDlg(null)} onDone={(n) => { setDlg(null); setNote(tn('Successfully imported %s user', 'Successfully imported %s users', Number(n))); setReload((x) => x + 1) }} />}
      {dlg === 'org' && <OrgPick onClose={() => setDlg(null)} onPick={(id) => run('setorg', { orgId: id })} />}
      {(dlg === 'delete' || dlg === 'reset' || dlg === 'register' || dlg === 'lock' || dlg === 'unlock') && (
        <Confirm action={dlg} count={picked.length} onClose={() => setDlg(null)} onGo={(d) => run(dlg, dlg === 'delete' ? { deleteTickets: d } : {})} />
      )}
    </div>
  )
}
