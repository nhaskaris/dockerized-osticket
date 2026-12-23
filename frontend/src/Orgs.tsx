import { FileLinks, FilesInput } from './FilesInput'
import { FormsDialog } from './RecordForms'
import { useEffect, useState } from 'react'
import { canManageForms, ownerExportUrl, AuthError, addOrg, addOrgNote, deleteOrgs, fetchOrg, fetchOrgForm, fetchOrgList, orgUsers, saveOrg, type FieldInfo, type OrgList, type OrgPageData } from './api'
import { Dialog } from './Actions'
import { UserPicker } from './Relations'
import { t } from './i18n'
import { SkPage, SkRows } from './Skeleton'

const bye = () => { location.href = '/scp/login.php' }
const msg = (e: unknown) => (e instanceof Error ? e.message : t('Something went wrong'))

function FormField({ f, value, onChange }: { f: FieldInfo; value: string; onChange: (v: string | string[]) => void }) {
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

function AddOrg({ csrf, onClose, onDone }: { csrf: string; onClose: () => void; onDone: (id: number) => void }) {
  const [groups, setGroups] = useState<{ title: string; fields: FieldInfo[] }[] | null>(null)
  const [vals, setVals] = useState<Record<string, string | string[]>>({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { fetchOrgForm().then((d) => setGroups(d.groups)).catch((e) => (e instanceof AuthError ? bye() : setError(msg(e)))) }, [])
  async function go() {
    setBusy(true)
    setError('')
    try { onDone((await addOrg(csrf, vals)).id) } catch (e) { setError(msg(e)); setBusy(false) }
  }
  return (
    <Dialog title={t('Add Organization')} onClose={onClose}>
      {groups?.map((g) => g.fields.filter((f) => f.editable).map((f) => <FormField key={f.key} f={f} value={String(vals[f.key] ?? '')} onChange={(v) => setVals({ ...vals, [f.key]: v })} />))}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !groups} onClick={go}>{t('Add Organization')}</button>
      </div>
    </Dialog>
  )
}

export function OrgList() {
  const [q, setQ] = useState('')
  const [applied, setApplied] = useState('')
  const [sort, setSort] = useState('name')
  const [dir, setDir] = useState('asc')
  const [page, setPage] = useState(1)
  const [data, setData] = useState<OrgList | null>(null)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [picked, setPicked] = useState<number[]>([])
  const [dlg, setDlg] = useState<'add' | 'delete' | null>(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let live = true
    fetchOrgList({ q: applied, page, sort, dir })
      .then((d) => { if (live) { setData(d); setError('') } })
      .catch((e) => { if (e instanceof AuthError) bye(); else if (live) setError(msg(e)) })
    return () => { live = false }
  }, [applied, page, sort, dir, reload])

  const rows = data?.rows ?? []
  const pages = data ? Math.max(1, Math.ceil(data.total / data.pageSize)) : 1
  const allOn = rows.length > 0 && rows.every((r) => picked.includes(r.id))
  const cols: [string, string][] = [['name', t('Name')], ['users', t('Users')], ['create', t('Created')], ['update', t('Last Updated')]]

  function sortBy(k: string) {
    if (k === sort) setDir(dir === 'asc' ? 'desc' : 'asc')
    else { setSort(k); setDir('asc') }
    setPage(1)
  }
  async function remove() {
    if (!data) return
    setDlg(null)
    try {
      const r = await deleteOrgs(data.csrf, picked)
      setNote(r.failed ? t('Not all selected items were updated') : t('Successfully managed selected organizations'))
      setPicked([])
      setReload((n) => n + 1)
    } catch (e) { if (e instanceof AuthError) bye(); else setError(msg(e)) }
  }

  return (
    <div className="users">
      <form className="usersearch" role="search" onSubmit={(e) => { e.preventDefault(); setApplied(q.trim()); setPage(1) }}>
        <input type="text" value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off" placeholder={t('Search organizations by name')} aria-label={t('Search')} />
        <button type="submit" className="send">{t('Search')}</button>
        {applied && <button type="button" className="btn" onClick={() => { setQ(''); setApplied(''); setPage(1) }}>{t('Clear search')}</button>}
      </form>
      <div className="usershead">
        <h1>{t('Organizations')}{data && <span className="count">({data.total})</span>}</h1>
        <div className="toolbar">
          {data?.can.create && <button className="btn" onClick={() => setDlg('add')}>＋ {t('Add Organization')}</button>}
          {data?.can.delete && <button className="btn danger" disabled={picked.length === 0} title={picked.length ? '' : t('Select organizations first')} onClick={() => setDlg('delete')}>{t('Delete')}{picked.length > 0 && ` (${picked.length})`}</button>}
        </div>
      </div>
      {note && <div className="state ok" role="status">{note} <button className="link-btn" onClick={() => setNote('')} aria-label={t('Close')}>✕</button></div>}
      {error && <div className="state err" role="alert">{error}</div>}
      <table className="utable">
        <thead>
          <tr>
            <th className="ck"><input type="checkbox" aria-label={t('Select all')} checked={allOn} onChange={() => setPicked(allOn ? [] : rows.map((r) => r.id))} /></th>
            {cols.map(([k, label]) => (
              <th key={k} aria-sort={sort === k ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}>
                <button onClick={() => sortBy(k)}>{label} <span aria-hidden="true">{sort === k ? (dir === 'asc' ? '▲' : '▼') : '↕'}</span></button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className={picked.includes(r.id) ? 'on' : ''}>
              <td className="ck"><input type="checkbox" aria-label={r.name} checked={picked.includes(r.id)} onChange={() => setPicked(picked.includes(r.id) ? picked.filter((i) => i !== r.id) : [...picked, r.id])} /></td>
              <td><a href={`#/orgs/org/${r.id}`}>{r.name}</a></td>
              <td>{r.users}</td><td>{r.created}</td><td>{r.updated}</td>
            </tr>
          ))}
          {data && rows.length === 0 && <tr><td colSpan={5} className="muted empty-row">{t('No organizations found!')}</td></tr>}
          {!data && !error && <SkRows cols={5} />}
        </tbody>
      </table>
      {data && data.total > 0 && (
        <div className="foot">
          <span />
          <span className="pager">
            {t('%1$s–%2$s of %3$s', (data.page - 1) * data.pageSize + 1, Math.min(data.total, data.page * data.pageSize), data.total)}
            <button disabled={page <= 1} onClick={() => setPage(page - 1)}>{t('Previous')}</button>
            <button disabled={page >= pages} onClick={() => setPage(page + 1)}>{t('Next')}</button>
          </span>
        </div>
      )}
      {dlg === 'add' && data && <AddOrg csrf={data.csrf} onClose={() => setDlg(null)} onDone={(id) => { location.hash = `#/orgs/org/${id}` }} />}
      {dlg === 'delete' && (
        <Dialog title={t('Delete')} onClose={() => setDlg(null)}>
          <p>{t('Are you sure you want to DELETE the selected organizations? Their users stay, but lose the organization.')} <small className="muted">({picked.length})</small></p>
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDlg(null)}>{t('Cancel')}</button>
            <button type="button" className="send danger" onClick={remove}>{t('Delete')}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}

function Settings({ o, onData, onClose }: { o: OrgPageData; onData: (d: OrgPageData) => void; onClose: () => void }) {
  const [vals, setVals] = useState<Record<string, string | string[]>>(() => {
    const v: Record<string, string | string[]> = {}
    o.groups.forEach((g) => g.fields.forEach((f) => { if (f.editable) v[f.key] = f.kind === 'file' ? (f.value as string[]) : String(f.value ?? '') }))
    return v
  })
  const [domain, setDomain] = useState(o.domain)
  const [manager, setManager] = useState(o.managerKey && o.managerKey !== '0' ? o.managerKey : '')
  const [sharing, setSharing] = useState<string>(o.sharing)
  const [collabAll, setCollabAll] = useState(o.collabAll)
  const [collabPrimary, setCollabPrimary] = useState(o.collabPrimary)
  const [assign, setAssign] = useState(o.assignManager)
  const [contacts, setContacts] = useState<number[]>(o.members.filter((m) => m.primary).map((m) => m.id))
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function go() {
    setBusy(true)
    setError('')
    try {
      onData(await saveOrg(o.csrf, o.id, { values: vals, domain, manager, collabAll, collabPrimary, assignManager: assign, sharing, contacts }))
      onClose()
    } catch (e) { if (e instanceof AuthError) bye(); else { setError(msg(e)); setBusy(false) } }
  }
  return (
    <Dialog title={t('Update Organization')} onClose={onClose}>
      <div className="dscroll">
        {o.groups.map((g) => g.fields.filter((f) => f.editable).map((f) => <FormField key={f.key} f={f} value={String(vals[f.key] ?? '')} onChange={(v) => setVals({ ...vals, [f.key]: v })} />))}
        <label className="dfield"><span>{t('Account Manager')}</span>
          <select value={manager} onChange={(e) => setManager(e.target.value)}>
            <option value="">— {t('None')} —</option>
            {o.agents.length > 0 && <optgroup label={t('Agents')}>{o.agents.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
            {o.teams.length > 0 && <optgroup label={t('Teams')}>{o.teams.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
          </select>
        </label>
        <label className="dcheck"><input type="checkbox" checked={assign} onChange={(e) => setAssign(e.target.checked)} /> {t('Assign tickets from this organization to the account manager')}</label>
        <label className="dfield"><span>{t('Email Domain')}</span><input type="text" value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="example.com" /></label>
        <label className="dfield"><span>{t('Ticket Sharing')}</span>
          <select value={sharing} onChange={(e) => setSharing(e.target.value)}>
            <option value="">{t('Disable')}</option>
            <option value="sharing-primary">{t('Primary contacts see all tickets')}</option>
            <option value="sharing-all">{t('All members see all tickets')}</option>
          </select>
        </label>
        <label className="dcheck"><input type="checkbox" checked={collabPrimary} onChange={(e) => setCollabPrimary(e.target.checked)} /> {t('Add primary contacts to all tickets from this organization')}</label>
        <label className="dcheck"><input type="checkbox" checked={collabAll} onChange={(e) => setCollabAll(e.target.checked)} /> {t('Add all members to all tickets from this organization')}</label>
        {o.members.length > 0 && (
          <fieldset className="dfield"><legend>{t('Primary Contacts')}</legend>
            {o.members.map((m) => (
              <label key={m.id} className="dcheck"><input type="checkbox" checked={contacts.includes(m.id)} onChange={() => setContacts(contacts.includes(m.id) ? contacts.filter((i) => i !== m.id) : [...contacts, m.id])} /> {m.name}</label>
            ))}
          </fieldset>
        )}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy} onClick={go}>{t('Save')}</button>
      </div>
    </Dialog>
  )
}

export function OrgPage({ id }: { id: number }) {
  const [o, setO] = useState<OrgPageData | null>(null)
  const [forms, setForms] = useState(false)
  const [error, setError] = useState('')
  const [tab, setTab] = useState<'users' | 'tickets' | 'notes'>('users')
  const [dlg, setDlg] = useState<'edit' | 'add' | 'delete' | null>(null)
  const [picked, setPicked] = useState<number[]>([])
  const [note, setNote] = useState('')
  const [msgText, setMsgText] = useState('')

  useEffect(() => { setO(null); setError(''); fetchOrg(id).then(setO).catch((e) => (e instanceof AuthError ? bye() : setError(msg(e)))) }, [id])
  if (error) return <div className="userpage"><p className="error" role="alert">{error}</p><a href="#/orgs">← {t('Organizations')}</a></div>
  if (!o) return <div className="userpage"><SkPage /></div>

  async function guard(p: Promise<OrgPageData>) {
    setMsgText('')
    try { setO(await p); return true } catch (e) { if (e instanceof AuthError) bye(); else setMsgText(msg(e)); return false }
  }
  async function removeMembers() {
    if (await guard(orgUsers(o!.csrf, o!.id, { op: 'remove', userIds: picked }))) setPicked([])
  }
  async function remove() {
    try { await deleteOrgs(o!.csrf, [o!.id]); location.hash = '#/orgs' } catch (e) { setDlg(null); if (e instanceof AuthError) bye(); else setMsgText(msg(e)) }
  }
  const sharingText = o.sharing === 'sharing-all' ? t('All members see all tickets') : o.sharing === 'sharing-primary' ? t('Primary contacts see all tickets') : t('Disable')

  return (
    <div className="userpage">
      <div className="crumbs"><a href="#/orgs">← {t('Organizations')}</a></div>
      <header className="userhead">
        <div className="who"><h1>{o.name}</h1></div>
        <span className="spacer" />
        <div className="actions">
          {o.can.edit && <button type="button" className="btn" onClick={() => setDlg('edit')}>{t('Edit')}</button>}
          {o.tickets.length > 0 && ownerExportUrl('org', o.id) && <a className="btn" href={ownerExportUrl('org', o.id)}>{t('Export tickets')}</a>}
          {o.can.edit && canManageForms() && <button type="button" className="btn" onClick={() => setForms(true)}>{t('Manage Forms')}</button>}
          {o.can.delete && <button type="button" className="btn danger" onClick={() => setDlg('delete')}>{t('Delete Organization')}</button>}
        </div>
      </header>
      {forms && <FormsDialog kind="organizations" id={o.id} onClose={() => setForms(false)} onSaved={() => { location.reload() }} />}
      {msgText && <p className="state err" role="alert">{msgText}</p>}

      <div className="usergrid">
        <section className="card usercard">
          <h2>{t('Profile')}</h2>
          {o.groups.map((g) => (
            <dl className="fields" key={g.title}>{g.fields.map((f) => <div className="field" key={f.key}><dt>{f.label}</dt><dd className={f.display ? '' : 'faded'}>{f.held?.length ? <FileLinks f={f} /> : f.display || '—'}</dd></div>)}</dl>
          ))}
        </section>
        <section className="card usercard">
          <h2>{t('Details')}</h2>
          <dl className="fields">
            <div className="field"><dt>{t('Account Manager')}</dt><dd className={o.manager ? '' : 'faded'}>{o.manager || '—'}</dd></div>
            <div className="field"><dt>{t('Email Domain')}</dt><dd className={o.domain ? '' : 'faded'}>{o.domain || '—'}</dd></div>
            <div className="field"><dt>{t('Ticket Sharing')}</dt><dd>{sharingText}</dd></div>
            <div className="field"><dt>{t('Created')}</dt><dd>{o.created}</dd></div>
            <div className="field"><dt>{t('Last Updated')}</dt><dd>{o.updated || '—'}</dd></div>
          </dl>
        </section>
      </div>

      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'users'} onClick={() => setTab('users')}>{t('Users')} ({o.members.length})</button>
        <button type="button" role="tab" aria-selected={tab === 'tickets'} onClick={() => setTab('tickets')}>{t('Tickets')} ({o.tickets.length})</button>
        <button type="button" role="tab" aria-selected={tab === 'notes'} onClick={() => setTab('notes')}>{t('Notes')} ({o.notes.length})</button>
      </div>

      {tab === 'users' && (
        <>
          {o.can.addUser && (
            <div className="toolbar tabtools">
              <button type="button" className="btn" onClick={() => setDlg('add')}>＋ {t('Add User')}</button>
              <button type="button" className="btn" disabled={picked.length === 0} onClick={removeMembers}>{t('Remove selected users')}{picked.length > 0 && ` (${picked.length})`}</button>
            </div>
          )}
          {o.members.length === 0 ? <p className="muted">{t('No users found!')}</p> : (
            <table className="utable">
              <thead><tr><th className="ck" /><th>{t('Name')}</th><th>{t('Email')}</th></tr></thead>
              <tbody>{o.members.map((m) => (
                <tr key={m.id}>
                  <td className="ck"><input type="checkbox" aria-label={m.name} checked={picked.includes(m.id)} onChange={() => setPicked(picked.includes(m.id) ? picked.filter((i) => i !== m.id) : [...picked, m.id])} /></td>
                  <td><a href={`#/users/user/${m.id}`}>{m.name}</a>{m.primary && <span className="ubadge"> {t('Primary contact')}</span>}</td>
                  <td>{m.email}</td>
                </tr>
              ))}</tbody>
            </table>
          )}
        </>
      )}
      {tab === 'tickets' && (o.tickets.length === 0 ? <p className="muted">{t('No tickets found')}</p> : (
        <table className="utable">
          <thead><tr><th>{t('Ticket')}</th><th>{t('Subject')}</th><th>{t('From')}</th><th>{t('Status')}</th><th>{t('Department')}</th><th>{t('Updated')}</th></tr></thead>
          <tbody>{o.tickets.map((k) => (
            <tr key={k.id}><td><a href={`#/ticket/${k.id}`}>#{k.number}</a></td><td>{k.subject}</td><td>{k.user}</td><td>{k.status}</td><td>{k.department}</td><td>{k.updated}</td></tr>
          ))}</tbody>
        </table>
      ))}
      {tab === 'notes' && (
        <div className="usernotes">
          {o.notes.map((n) => <article key={n.id} className="card"><header><b>{n.poster}</b> <small className="muted">{n.when}</small></header><div dangerouslySetInnerHTML={{ __html: n.body }} /></article>)}
          {o.notes.length === 0 && <p className="muted">{t('No notes yet')}</p>}
          {o.can.edit && (
            <div className="newnote">
              <textarea rows={3} value={note} placeholder={t('Add a note')} onChange={(e) => setNote(e.target.value)} />
              <button type="button" className="send" disabled={!note.trim()} onClick={async () => { if (await guard(addOrgNote(o.csrf, o.id, note))) setNote('') }}>{t('Post note')}</button>
            </div>
          )}
        </div>
      )}

      {dlg === 'edit' && <Settings o={o} onData={setO} onClose={() => setDlg(null)} />}
      {dlg === 'add' && <UserPicker title={t('Add User')} onClose={() => setDlg(null)} onPick={async (u) => { setO(await orgUsers(o.csrf, o.id, { op: 'add', userId: u.id })); setDlg(null) }} />}
      {dlg === 'delete' && (
        <Dialog title={t('Delete Organization')} onClose={() => setDlg(null)}>
          <p>{t('Are you sure you want to DELETE the selected organizations? Their users stay, but lose the organization.')}</p>
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDlg(null)}>{t('Cancel')}</button>
            <button type="button" className="send danger" onClick={remove}>{t('Delete Organization')}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
