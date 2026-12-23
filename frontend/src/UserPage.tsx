import { FileLinks, FilesInput } from './FilesInput'
import { FormsDialog } from './RecordForms'
import { useCallback, useEffect, useState } from 'react'
import { canManageForms, hasAudit, ownerExportUrl, AuthError, addUserNote, fetchOrgs, fetchUser, saveUser, setUserOrg, userAccount, userAction, type AccountOp, type FieldInfo, type UserPageData } from './api'
import { Dialog } from './Actions'
import { AuditDialog } from './Audit'
import { t } from './i18n'
import { SkPage } from './Skeleton'

type Props = { id: number }

function Field({ f, value, onChange }: { f: FieldInfo; value: string; onChange: (v: string | string[]) => void }) {
  if (f.kind === 'file') return <div className="dfield"><span>{f.label}{f.required && ' *'}</span><FilesInput f={f} onChange={onChange} /></div>
  return (
    <label className="dfield"><span>{f.label}{f.required && ' *'}</span>
      {f.kind === 'memo'
        ? <textarea rows={3} value={value} onChange={(e) => onChange(e.target.value)} />
        : f.kind === 'choice' && !f.multi
          ? <select value={value} onChange={(e) => onChange(e.target.value)}><option value="">—</option>{f.choices.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}</select>
          : <input type="text" value={value} onChange={(e) => onChange(e.target.value)} />}
    </label>
  )
}

function Profile({ u, onData, fail }: { u: UserPageData; onData: (d: UserPageData) => void; fail: (e: unknown) => void }) {
  const [editing, setEditing] = useState(false)
  const [vals, setVals] = useState<Record<string, string | string[]>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function start() {
    const v: Record<string, string | string[]> = {}
    u.groups.forEach((g) => g.fields.forEach((f) => { if (f.editable) v[f.key] = f.kind === 'file' ? (f.value as string[]) : String(f.value ?? '') }))
    setVals(v)
    setError('')
    setEditing(true)
  }
  async function save() {
    setBusy(true)
    setError('')
    try {
      onData(await saveUser(u.csrf, u.id, vals))
      setEditing(false)
    } catch (e) {
      if (e instanceof AuthError) fail(e)
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card usercard">
      <div className="cardhead">
        <h2>{t('Profile')}</h2>
        {u.can.edit && !editing && <button type="button" className="btn" onClick={start}>{t('Edit')}</button>}
      </div>
      {u.groups.map((g) => (
        <div key={g.title} className="formblock">
          {u.groups.length > 1 && <h3>{g.title}</h3>}
          {editing
            ? g.fields.filter((f) => f.editable).map((f) => <Field key={f.key} f={f} value={String(vals[f.key] ?? '')} onChange={(v) => setVals({ ...vals, [f.key]: v })} />)
            : <dl className="fields">{g.fields.map((f) => <div className="field" key={f.key}><dt>{f.label}</dt><dd className={f.display ? '' : 'faded'}>{f.held?.length ? <FileLinks f={f} /> : f.display || '—'}</dd></div>)}</dl>}
        </div>
      ))}
      {editing && (
        <>
          {error && <p className="error" role="alert">{error}</p>}
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setEditing(false)}>{t('Cancel')}</button>
            <button type="button" className="send" disabled={busy} onClick={save}>{busy ? t('Saving…') : t('Save')}</button>
          </div>
        </>
      )}
    </section>
  )
}

function OrgDialog({ u, onData, onClose }: { u: UserPageData; onData: (d: UserPageData) => void; onClose: () => void }) {
  const [orgs, setOrgs] = useState<{ id: number; name: string }[] | null>(null)
  const [id, setId] = useState(u.org?.id ?? 0)
  const [error, setError] = useState('')
  useEffect(() => { fetchOrgs().then(setOrgs).catch(() => setOrgs([])) }, [])
  async function go() {
    try { onData(await setUserOrg(u.csrf, u.id, id)); onClose() } catch (e) { setError(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  return (
    <Dialog title={t('Organization')} onClose={onClose}>
      <label className="dfield"><span>{t('Organization')}</span>
        <select value={id} onChange={(e) => setId(Number(e.target.value))}>
          <option value={0}>— {t('None')} —</option>
          {orgs?.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" onClick={go}>{t('Save')}</button>
      </div>
    </Dialog>
  )
}

function AccountDialog({ u, onData, onClose }: { u: UserPageData; onData: (d: UserPageData) => void; onClose: () => void }) {
  const a = u.account!
  const [username, setUsername] = useState(a.username)
  const [password, setPassword] = useState('')
  const [locked, setLocked] = useState(a.locked)
  const [pwreset, setPwreset] = useState(a.pwreset)
  const [forbidPw, setForbidPw] = useState(a.forbidPw)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function go() {
    setBusy(true)
    try { onData(await userAccount(u.csrf, u.id, { op: 'update', username, password, locked, pwreset, forbidPw })); onClose() }
    catch (e) { setError(e instanceof Error ? e.message : t('Something went wrong')) }
    finally { setBusy(false) }
  }
  return (
    <Dialog title={t('Manage Account')} onClose={onClose}>
      <label className="dfield"><span>{t('Username')}</span><input type="text" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" /></label>
      <label className="dfield"><span>{t('New password')}</span><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" /></label>
      <label className="dcheck"><input type="checkbox" checked={locked} onChange={(e) => setLocked(e.target.checked)} /> {t('Account is administratively locked')}</label>
      <label className="dcheck"><input type="checkbox" checked={pwreset} onChange={(e) => setPwreset(e.target.checked)} /> {t('Password reset is required')}</label>
      <label className="dcheck"><input type="checkbox" checked={forbidPw} onChange={(e) => setForbidPw(e.target.checked)} /> {t('User cannot change the password')}</label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy} onClick={go}>{t('Save')}</button>
      </div>
    </Dialog>
  )
}

export default function UserPage({ id }: Props) {
  const [u, setU] = useState<UserPageData | null>(null)
  const [forms, setForms] = useState(false)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [tab, setTab] = useState<'tickets' | 'notes'>('tickets')
  const [dialog, setDialog] = useState<'org' | 'account' | 'delete' | null>(null)
  const [menu, setMenu] = useState(false)
  const [audit, setAudit] = useState(false)
  const [msg, setMsg] = useState('')
  const [delTickets, setDelTickets] = useState(false)

  const fail = useCallback((e: unknown) => {
    if (e instanceof AuthError) location.href = '/scp/login.php'
    else setError(e instanceof Error ? e.message : t('Something went wrong'))
  }, [])
  useEffect(() => { setU(null); setError(''); fetchUser(id).then(setU).catch(fail) }, [id, fail])
  useEffect(() => {
    if (!menu) return
    const close = (e: MouseEvent) => { if (!(e.target as HTMLElement).closest('.actions-menu')) setMenu(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [menu])

  if (error) return <div className="userpage"><p className="error" role="alert">{error}</p><a href="#/users">← {t('User Directory')}</a></div>
  if (!u) return <div className="userpage"><SkPage /></div>

  async function account(o: AccountOp, done: string) {
    setMenu(false)
    setMsg('')
    try { setU(await userAccount(u!.csrf, u!.id, o)); setMsg(done) } catch (e) { fail(e); if (!(e instanceof AuthError)) setMsg(e instanceof Error ? e.message : '') }
  }
  async function remove() {
    try {
      await userAction(u!.csrf, 'delete', [u!.id], { deleteTickets: delTickets })
      location.hash = '#/users'
    } catch (e) { setDialog(null); fail(e) }
  }
  async function addNote() {
    if (!note.trim()) return
    try { setU(await addUserNote(u!.csrf, u!.id, note)); setNote('') } catch (e) { fail(e) }
  }

  return (
    <div className="userpage">
      <div className="crumbs"><a href="#/users">← {t('User Directory')}</a></div>
      <header className="userhead">
        {u.avatar ? <img className="avatar big" src={u.avatar} alt="" /> : <span className="avatar big" aria-hidden="true">{u.name.slice(0, 1)}</span>}
        <div className="who">
          <h1>{u.name}</h1>
          <p className="muted">{u.email}</p>
          <p><span className={'ubadge' + (u.account?.locked ? ' bad' : '')}>{u.status}</span>{u.org && <> · <button type="button" className="link-btn" onClick={() => u.can.edit && setDialog('org')}>{u.org.name}</button></>}</p>
        </div>
        <span className="spacer" />
        <div className="actions">
          {u.can.manage && !u.account && <button type="button" className="btn" onClick={() => account({ op: 'register' }, t('Account activation e-mail sent'))}>{t('Register')}</button>}
          {u.can.manage && u.account && <button type="button" className="btn" onClick={() => setDialog('account')}>{t('Manage Account')}</button>}
          <a className="btn" href={`#/new/user/${u.id}`}>{t('New ticket')}</a>
          {u.tickets.length > 0 && ownerExportUrl('user', u.id) && <a className="btn" href={ownerExportUrl('user', u.id)}>{t('Export tickets')}</a>}
          {u.can.edit && canManageForms() && <button type="button" className="btn" onClick={() => setForms(true)}>{t('Manage Forms')}</button>}
          {u.can.delete && <button type="button" className="btn danger" onClick={() => setDialog('delete')}>{t('Delete User')}</button>}
          <div className="actions-menu">
            <button type="button" className="btn" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>{t('More')} ▾</button>
            {menu && (
              <div className="pop" role="menu">
                {u.account && (u.account.confirmed
                  ? <button type="button" role="menuitem" onClick={() => account({ op: 'reset' }, t('Password reset e-mail sent'))}>{t('Send Password Reset Email')}</button>
                  : <button type="button" role="menuitem" onClick={() => account({ op: 'activation' }, t('Account activation e-mail sent'))}>{t('Send Activation Email')}</button>)}
                {(u.audit || hasAudit()) && <button type="button" role="menuitem" onClick={() => { setMenu(false); setAudit(true) }}>{t('View Audit Log')}</button>}
                {u.can.edit && <button type="button" role="menuitem" onClick={() => { setMenu(false); setDialog('org') }}>{u.org ? t('Change Organization') : t('Add Organization')}</button>}
              </div>
            )}
          </div>
        </div>
      </header>
      {forms && <FormsDialog kind="users" id={u.id} onClose={() => setForms(false)} onSaved={() => { fetchUser(u.id).then(setU).catch(fail) }} />}
      {msg && <p className="state ok" role="status">{msg}</p>}
      {audit && <AuditDialog scope="user" id={u.id} title={t('Audit Logs')} onClose={() => setAudit(false)} />}

      <div className="usergrid">
        <Profile u={u} onData={setU} fail={fail} />
        <section className="card usercard">
          <h2>{t('Details')}</h2>
          <dl className="fields">
            <div className="field"><dt>{t('Status')}</dt><dd>{u.status}</dd></div>
            <div className="field"><dt>{t('Organization')}</dt><dd className={u.org ? '' : 'faded'}>{u.org?.name ?? '—'}</dd></div>
            <div className="field"><dt>{t('Created')}</dt><dd>{u.created}</dd></div>
            <div className="field"><dt>{t('Updated')}</dt><dd>{u.updated}</dd></div>
          </dl>
        </section>
      </div>

      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'tickets'} onClick={() => setTab('tickets')}>{t('Tickets')} ({u.tickets.length})</button>
        <button type="button" role="tab" aria-selected={tab === 'notes'} onClick={() => setTab('notes')}>{t('Notes')} ({u.notes.length})</button>
      </div>
      {tab === 'tickets' && (u.tickets.length === 0 ? <p className="muted">{t('No tickets found')}</p> : (
        <table className="utable">
          <thead><tr><th>{t('Ticket')}</th><th>{t('Subject')}</th><th>{t('Status')}</th><th>{t('Department')}</th><th>{t('Created')}</th><th>{t('Updated')}</th></tr></thead>
          <tbody>{u.tickets.map((k) => (
            <tr key={k.id}>
              <td><a href={`#/ticket/${k.id}`}>#{k.number}</a></td><td>{k.subject}</td><td>{k.status}</td><td>{k.department}</td><td>{k.created}</td><td>{k.updated}</td>
            </tr>
          ))}</tbody>
        </table>
      ))}
      {tab === 'notes' && (
        <div className="usernotes">
          {u.notes.map((n) => <article key={n.id} className="card"><header><b>{n.poster}</b> <small className="muted">{n.when}</small></header><div dangerouslySetInnerHTML={{ __html: n.body }} /></article>)}
          {u.notes.length === 0 && <p className="muted">{t('No notes yet')}</p>}
          {u.can.note && (
            <div className="newnote">
              <textarea rows={3} value={note} placeholder={t('Add a note')} onChange={(e) => setNote(e.target.value)} />
              <button type="button" className="send" disabled={!note.trim()} onClick={addNote}>{t('Post note')}</button>
            </div>
          )}
        </div>
      )}

      {dialog === 'org' && <OrgDialog u={u} onData={setU} onClose={() => setDialog(null)} />}
      {dialog === 'account' && u.account && <AccountDialog u={u} onData={setU} onClose={() => setDialog(null)} />}
      {dialog === 'delete' && (
        <Dialog title={t('Delete User')} onClose={() => setDialog(null)}>
          <p>{t('Are you sure you want to DELETE the selected users? This cannot be undone.')}</p>
          <label className="dcheck"><input type="checkbox" checked={delTickets} onChange={(e) => setDelTickets(e.target.checked)} /> {t('Also delete all tickets of these users')}</label>
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDialog(null)}>{t('Cancel')}</button>
            <button type="button" className="send danger" onClick={remove}>{t('Delete User')}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
