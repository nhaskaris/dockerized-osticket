import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api, ApiError, type Me, type Page, type Ticket, type TicketDetail } from './v1'
import { safeHtml } from './safeHtml'

/* A preview of the screens that already run on the new Django backend (/api/v1): sign-in, the ticket list, one
   ticket and changing the password. Everything else of the agent panel still lives in the PHP version. */

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '')
const fullName = (m: { firstname: string; lastname: string; username: string }) => [m.firstname, m.lastname].filter(Boolean).join(' ') || m.username

function useHash() {
  const [hash, setHash] = useState(location.hash || '#/tickets')
  useEffect(() => {
    const on = () => setHash(location.hash || '#/tickets')
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return hash
}

function Errors({ error }: { error: ApiError | null }) {
  if (!error) return null
  const lines = Object.values(error.errors).flat()
  return <div className="nx-err" role="alert">{error.message}{lines.length > 0 && ': ' + lines.join(' ')}</div>
}

function Skeleton({ rows = 6 }: { rows?: number }) {
  return <div aria-busy="true" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <div key={i} className="nx-skel" style={{ width: `${95 - ((i * 13) % 30)}%` }} />)}</div>
}

function SignInForm({ onDone }: { onDone: (m: Me) => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const f = new FormData(e.currentTarget)
    setBusy(true); setError(null)
    try {
      onDone(await api<Me>('POST', '/auth/sessions', { username: f.get('username'), password: f.get('password') }))
    } catch (x) {
      setError(x instanceof ApiError ? x : new ApiError(0, 'Network error', 'The server did not answer.'))
    } finally { setBusy(false) }
  }
  return (
    <div className="nx">
      <form className="nx-card nx-login" onSubmit={submit}>
        <h1>Sign in</h1>
        <div className="nx-muted" style={{ fontSize: 13 }}>New backend (preview): your agent user name and password.</div>
        <label htmlFor="nx-u">User name or email</label>
        <input id="nx-u" name="username" type="text" autoComplete="username" autoFocus required maxLength={255} />
        <label htmlFor="nx-p">Password</label>
        <input id="nx-p" name="password" type="password" autoComplete="current-password" required maxLength={128} />
        <Errors error={error} />
        <div style={{ marginTop: 16 }}><button className="nx-btn" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button></div>
      </form>
    </div>
  )
}

type Filters = { status: 'open' | 'closed' | 'any'; mine: boolean; q: string; ordering: string; page: number }

function TicketList() {
  const [f, setF] = useState<Filters>({ status: 'open', mine: false, q: '', ordering: '-created', page: 1 })
  const [qText, setQText] = useState('')
  const [data, setData] = useState<Page<Ticket> | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  useEffect(() => { const h = setTimeout(() => setF((p) => (p.q === qText.trim() ? p : { ...p, q: qText.trim(), page: 1 })), 350); return () => clearTimeout(h) }, [qText])
  useEffect(() => {
    const ctl = new AbortController()
    const p = new URLSearchParams({ status: f.status, ordering: f.ordering, page: String(f.page) })
    if (f.mine) p.set('assignee', 'me')
    if (f.q) p.set('q', f.q)
    api<Page<Ticket>>('GET', '/tickets?' + p, undefined, ctl.signal).then((d) => { setData(d); setError(null) }).catch((x) => { if (x.name !== 'AbortError') setError(x) })
    return () => ctl.abort()
  }, [f])
  const set = (patch: Partial<Filters>) => { setData(null); setF((p) => ({ ...p, page: 1, ...patch })) }
  const size = 25
  const pages = data ? Math.max(1, Math.ceil(data.count / size)) : 1
  return (
    <>
      <div className="nx-filters">
        <div className="nx-seg" role="group" aria-label="Status">
          {(['open', 'closed', 'any'] as const).map((s) => <button key={s} aria-pressed={f.status === s} onClick={() => set({ status: s })}>{s[0].toUpperCase() + s.slice(1)}</button>)}
        </div>
        <label style={{ margin: 0, display: 'flex', gap: 6, alignItems: 'center', fontWeight: 500 }}><input type="checkbox" checked={f.mine} onChange={(e) => set({ mine: e.target.checked })} /> Assigned to me</label>
        <input type="search" placeholder="Number or subject" aria-label="Search" value={qText} onChange={(e) => setQText(e.target.value)} />
        <select aria-label="Sort" value={f.ordering} onChange={(e) => set({ ordering: e.target.value })}>
          <option value="-created">Newest first</option><option value="created">Oldest first</option><option value="-updated">Recently updated</option><option value="number">Number</option><option value="due">Due date</option>
        </select>
      </div>
      <div className="nx-card">
        <Errors error={error} />
        {!data && !error && <Skeleton />}
        {data && data.results.length === 0 && <div className="nx-empty">No tickets here.</div>}
        {data && data.results.length > 0 && (
          <div style={{ overflowX: 'auto' }}>
            <table className="nx-table">
              <thead><tr><th>Number</th><th>Subject</th><th>Status</th><th className="nx-hide-s">Priority</th><th className="nx-hide-s">Department</th><th className="nx-hide-s">Assigned to</th><th>From</th><th className="nx-hide-s">Created</th></tr></thead>
              <tbody>
                {data.results.map((t) => (
                  <tr key={t.id}>
                    <td><a href={`#/tickets/${t.id}`}>{t.number}</a></td>
                    <td>{t.subject || <span className="nx-muted">(no subject)</span>} {t.is_overdue && <span className="nx-pill overdue">Overdue</span>}</td>
                    <td><span className={'nx-pill ' + (t.status?.state === 'closed' ? 'closed' : '')}>{t.status?.name ?? ''}</span></td>
                    <td className="nx-hide-s">{t.priority?.name ?? ''}</td>
                    <td className="nx-hide-s">{t.department?.name ?? ''}</td>
                    <td className="nx-hide-s">{t.assignee?.name ?? t.team?.name ?? <span className="nx-muted">Unassigned</span>}</td>
                    <td>{t.user?.name ?? ''}</td>
                    <td className="nx-hide-s nx-muted">{when(t.created)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && (
          <div className="nx-pager">
            <span>{data.count} ticket{data.count === 1 ? '' : 's'}</span>
            <button className="nx-btn plain" disabled={!data.previous} onClick={() => setF((p) => ({ ...p, page: p.page - 1 }))}>Previous</button>
            <span>Page {f.page} of {pages}</span>
            <button className="nx-btn plain" disabled={!data.next} onClick={() => setF((p) => ({ ...p, page: p.page + 1 }))}>Next</button>
          </div>
        )}
      </div>
    </>
  )
}

function TicketView({ id }: { id: number }) {
  const [t, setT] = useState<TicketDetail | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  useEffect(() => {
    const ctl = new AbortController()
    setT(null); setError(null)
    api<TicketDetail>('GET', `/tickets/${id}`, undefined, ctl.signal).then(setT).catch((x) => { if (x.name !== 'AbortError') setError(x) })
    return () => ctl.abort()
  }, [id])
  return (
    <>
      <p><a href="#/tickets">← All tickets</a></p>
      <Errors error={error} />
      {!t && !error && <div className="nx-card"><Skeleton rows={8} /></div>}
      {t && (
        <>
          <div className="nx-card">
            <div style={{ padding: '14px 16px 0' }}><span className="nx-muted">#{t.number}</span><h2 style={{ margin: '2px 0 0', fontSize: 20 }}>{t.subject || '(no subject)'}</h2></div>
            <dl className="nx-facts">
              <div><dt>Status</dt><dd>{t.status?.name}</dd></div>
              <div><dt>Priority</dt><dd>{t.priority?.name ?? '–'}</dd></div>
              <div><dt>Department</dt><dd>{t.department?.name ?? '–'}</dd></div>
              <div><dt>Assigned to</dt><dd>{t.assignee?.name ?? t.team?.name ?? 'Unassigned'}</dd></div>
              <div><dt>From</dt><dd>{t.user ? `${t.user.name}${t.user.email ? ' <' + t.user.email + '>' : ''}` : '–'}</dd></div>
              <div><dt>Source</dt><dd>{t.source}</dd></div>
              <div><dt>Created</dt><dd>{when(t.created)}</dd></div>
              <div><dt>Last updated</dt><dd>{when(t.updated)}</dd></div>
              {t.due_date && <div><dt>Due</dt><dd>{when(t.due_date)}</dd></div>}
              {t.closed && <div><dt>Closed</dt><dd>{when(t.closed)}</dd></div>}
            </dl>
          </div>
          {t.thread.entries.length === 0 && <div className="nx-empty">No messages.</div>}
          {t.thread.entries.map((e) => (
            <article key={e.id} className={'nx-entry ' + e.type}>
              <header><b>{e.staff?.name ?? e.poster}</b><span>{e.type === 'note' ? 'internal note' : e.type === 'response' ? 'reply' : 'message'}</span><span>{when(e.created)}</span></header>
              {e.title && <div style={{ fontWeight: 600 }}>{e.title}</div>}
              {e.format === 'html'
                ? <div className="nx-body" dangerouslySetInnerHTML={{ __html: safeHtml(e.body) }} />
                : <div className="nx-body text">{e.body}</div>}
            </article>
          ))}
        </>
      )}
    </>
  )
}

function PasswordForm() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const [done, setDone] = useState(false)
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    const f = new FormData(form)
    setBusy(true); setError(null); setDone(false)
    try {
      await api('PUT', '/me/password', { current_password: f.get('current_password'), new_password: f.get('new_password') })
      form.reset(); setDone(true)
    } catch (x) { setError(x instanceof ApiError ? x : new ApiError(0, 'Network error', 'The server did not answer.')) } finally { setBusy(false) }
  }
  return (
    <>
      <p><a href="#/tickets">← All tickets</a></p>
      <form className="nx-card nx-form" onSubmit={submit}>
        <h2 style={{ margin: 0, fontSize: 18 }}>Change your password</h2>
        <div className="nx-muted" style={{ fontSize: 13 }}>At least 12 characters, not a common password, not only digits. It is stored as Argon2id.</div>
        <label htmlFor="nx-c">Current password</label>
        <input id="nx-c" name="current_password" type="password" autoComplete="current-password" required maxLength={128} />
        <label htmlFor="nx-n">New password</label>
        <input id="nx-n" name="new_password" type="password" autoComplete="new-password" required maxLength={128} />
        <Errors error={error} />
        {done && <div className="nx-ok" role="status">Password changed. Your other sessions were signed out.</div>}
        <div style={{ marginTop: 16 }}><button className="nx-btn" disabled={busy}>{busy ? 'Saving…' : 'Change password'}</button></div>
      </form>
    </>
  )
}

export default function Next() {
  const [me, setMe] = useState<Me | null | undefined>(undefined)
  const [failed, setFailed] = useState<ApiError | null>(null)
  const hash = useHash()
  useEffect(() => {
    api<Me>('GET', '/me').then(setMe).catch((x: ApiError) => { if (x.status === 401) setMe(null); else setFailed(x) })
  }, [])
  const signOut = useCallback(async () => { try { await api('DELETE', '/auth/sessions/current') } finally { setMe(null); location.hash = '#/tickets' } }, [])

  if (failed) return <div className="nx"><div className="nx-card nx-login"><Errors error={failed} /></div></div>
  if (me === undefined) return <div className="nx"><Skeleton /></div>
  if (me === null) return <SignInForm onDone={setMe} />

  const ticket = /^#\/tickets\/(\d+)$/.exec(hash)
  return (
    <div className="nx">
      <div className="nx-bar">
        <h1>Tickets</h1>
        <span className="nx-muted">{fullName(me)}{me.departments.length > 0 && ' · ' + me.departments.map((d) => d.name).join(', ')}</span>
        <a href="#/password">Password</a>
        <button className="nx-btn plain" onClick={signOut}>Sign out</button>
      </div>
      <div className="nx-note">Preview of the new backend (Django, <code>/api/v1</code>). Only sign-in, the ticket list, a ticket and your password are ported so far; the rest of the panel is still the PHP version at <a href="/scp/">/scp/</a>.</div>
      {hash === '#/password' ? <PasswordForm /> : ticket ? <TicketView id={Number(ticket[1])} /> : <TicketList />}
    </div>
  )
}
