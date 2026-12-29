import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { t } from './i18n'
import { ApiError, get, go, post, url, type Group } from './capi'
import { Attach, Errors, Field, Link, Message, Raw, Spinner, botCheck, resetBotCheck, startValues, useNotify, useSession } from './PortalUi'

// ---- the list of a person's tickets
type Row = { id: number; number: string; date: string; status: string; state: string; subject: string; dept: string; unread: boolean; collab: boolean }
type List = {
  rows: Row[]; total: number; page: number; pages: number; limit: number; open: number; closed: number; status: string; sort: string; order: string
  topics: { id: number; name: string; count: number }[]; guestTicket?: number
}

export function TicketList() {
  const [q, setQ] = useState(() => Object.fromEntries(new URLSearchParams(location.search)) as Record<string, string>)
  const [kw, setKw] = useState(q.keywords ?? '')
  const [d, setD] = useState<List | null>(null)
  const [err, setErr] = useState('')
  const sess = useSession()
  useEffect(() => {
    let live = true
    get<List>('tickets', q).then((x) => { if (live) setD(x) }).catch((e) => { if (e instanceof ApiError && e.status === 401) location.href = url('login.php'); else setErr(e.message) })
    return () => { live = false }
  }, [q])
  // the address follows the list, so a reload or a shared link shows the same thing
  const set = (patch: Record<string, string>) => {
    const next: Record<string, string> = { ...q, ...patch }
    for (const k of Object.keys(next)) if (!next[k]) delete next[k]
    history.replaceState(null, '', `${url('tickets.php')}${Object.keys(next).length ? '?' + new URLSearchParams(next) : ''}`)
    setQ(next)
  }
  if (err) return <div className="msg-page"><p>{err}</p></div>
  if (!d) return <Spinner />
  if (d.guestTicket) { go(url(`tickets.php?id=${d.guestTicket}`), true); return <Spinner /> }
  const neg = d.order === 'desc' ? 'asc' : 'desc'
  const sortBy = (k: string) => set({ sort: k, order: d.sort === k ? neg : 'asc', p: '' })
  const filtered = !!(q.keywords || q.topic_id || q.sort)
  const showing = d.total ? `${t('Showing')} ${(d.page - 1) * d.limit + 1} - ${Math.min(d.total, d.page * d.limit)} ${t('of')} ${d.total}` : ''
  return (
    <>
      {d.total === 0 && !filtered && !d.open && !d.closed
        ? <div className="msg-page"><p>{t('You have no tickets yet.')}</p><Link to="open.php" className="btn-primary">{t('Open a New Ticket')}</Link></div>
        : (
        <>
          <div className="search well">
            <div className="search-header">
              <form onSubmit={(e: FormEvent) => { e.preventDefault(); set({ keywords: kw.trim(), p: '' }) }} id="ticketSearchForm">
                <div className="input-container">
                  <input type="text" name="keywords" placeholder={t('Search Keywords...')} value={kw} onChange={(e) => setKw(e.target.value)} />
                  <input type="submit" value={t('Search')} className="button blue" />
                </div>
                <div className="filter-container">
                  <label>{t('Help Topic')}:</label>
                  <select className="modern-select" value={q.topic_id ?? ''} onChange={(e) => set({ topic_id: e.target.value, p: '' })}>
                    <option value="">— {t('All Help Topics')} —</option>
                    {d.topics.map((x) => <option key={x.id} value={x.id}>{`${x.name} (${x.count})`}</option>)}
                  </select>
                </div>
              </form>
            </div>
            {filtered && <div className="clear-filters"><a href={url('tickets.php')} onClick={(e) => { e.preventDefault(); setKw(''); history.replaceState(null, '', url('tickets.php')); setQ({}) }}><i className="icon-remove-circle" /> {t('Clear all filters and sort')}</a></div>}
          </div>
          <div className="ticket-list-header">
            <h1><a href={url('tickets.php')} onClick={(e) => { e.preventDefault(); set({}) }}><i className="refresh icon-refresh" /> {t('Tickets')}{d.total > 0 ? ` (${d.total})` : ''}</a></h1>
            <div className="states-pills">
              {d.open !== 0 && <a className={`state-pill${d.status === 'open' ? ' active' : ''}`} href="#open" onClick={(e) => { e.preventDefault(); set({ status: 'open', p: '' }) }}><i className="icon-file-alt" /> {t('Open')} <span className="count">{d.open > 0 ? d.open : ''}</span></a>}
              {d.closed !== 0 && <a className={`state-pill${d.status === 'closed' ? ' active' : ''}`} href="#closed" onClick={(e) => { e.preventDefault(); set({ status: 'closed', p: '' }) }}><i className="icon-file-text" /> {t('Closed')} <span className="count">{d.closed > 0 ? d.closed : ''}</span></a>}
            </div>
          </div>
          <table id="ticketTable">
            <caption>{`${showing} ${d.status === 'closed' ? t('Closed Tickets') : t('Open Tickets')}`}</caption>
            <thead>
              <tr>
                {([['id', t('Ticket #')], ['date', t('Date')], ['status', t('Status')], ['subject', t('Subject')], ['dept', t('Dept')]] as const).map(([k, label]) => (
                  <th key={k}><a href="#sort" onClick={(e) => { e.preventDefault(); sortBy(k) }}>{label} <i className="icon-sort" /></a></th>
                ))}
              </tr>
            </thead>
            <tbody>
              {d.rows.length === 0 && <tr><td colSpan={5} className="no-records">{t('Your query did not match any records')}</td></tr>}
              {d.rows.map((r) => (
                <tr key={r.id}>
                  <td><Link to={`tickets.php?id=${r.id}`}>{r.unread ? <strong>{r.number}</strong> : r.number}</Link></td>
                  <td>{r.date}</td>
                  <td><span className={`status-badge ${r.state}`}>{r.status}</span></td>
                  <td><Link to={`tickets.php?id=${r.id}`} className="subject-link">{r.collab && <i className="icon-group" />} {r.unread ? <strong>{r.subject}</strong> : r.subject}</Link></td>
                  <td><span className="truncate">{r.dept}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
          {d.pages > 1 && (
            <div className="pagination">
              {Array.from({ length: d.pages }, (_, i) => i + 1).map((p) => (
                p === d.page ? <b key={p}>{p}</b> : <a key={p} href="#page" onClick={(e) => { e.preventDefault(); set({ p: String(p) }) }}>{p}</a>
              ))}
            </div>
          )}
        </>
      )}
      {sess.user?.guest && null}
    </>
  )
}

// ---- one ticket
type Entry = { kind: 'entry'; id: number; type: string; who: string; mine: boolean; avatar: string | null; title: string; created: string; edited: boolean; html: string; files: { name: string; size: number; url: string }[] }
type Event = { kind: 'event'; id: number; html: string; created: string }
type Ticket = {
  id: number; number: string; subject: string; status: string; state: string; dept: string; created: string; name: string; email: string; phone: string
  sections: { title: string; rows: { label: string; html: string }[] }[]; thread: (Entry | Event)[]
  canReply: boolean; reopens: boolean; closedFinal: boolean; mergedInto: number; canEdit: boolean; pdf: string; richText: boolean; offerAccount: boolean
  files: { enabled: boolean; max: number; types: string[] }
}

function ThreadEntry({ e }: { e: Entry }) {
  return (
    <div className={`thread-entry ${e.type}${e.avatar ? ' avatar' : ''}`}>
      <div className="thread-meta-column">
        <div className="avatar-stack">
          {e.avatar ? <img className="avatar" alt="" src={e.avatar} width={64} height={64} /> : <img className="avatar" alt="" src={url('images/avatar-sprite-ateam.png')} width={64} height={64} />}
        </div>
        <div className="meta-stack">
          <div className="name-time"><b>{e.who}</b><div className="thread-time"><time>{e.created}</time></div></div>
          <div className="thread-title-stacked"><span className="faded title truncate" style={{ maxWidth: 220, display: 'block', marginTop: 6 }}>{e.title}</span></div>
        </div>
        {e.edited && <span className="label label-bare" style={{ marginTop: 6 }}>{t('Edited')}</span>}
      </div>
      <div className="thread-body" id={`thread-id-${e.id}`}>
        <Raw html={e.html} />
        <div className="clear" />
        {e.files.length > 0 && (
          <div className="attachments">
            {e.files.map((f) => (
              <span key={f.url} className="attachment-info"><i className="icon-paperclip icon-flip-horizontal" /> <a className="no-pjax truncate filename" href={f.url} target="_blank" rel="noreferrer">{f.name}</a> <small className="filesize faded">{f.size > 1048576 ? `${(f.size / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(f.size / 1024))} KB`}</small></span>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export function TicketView({ id }: { id: number }) {
  const [tk, setTk] = useState<Ticket | null>(null)
  const [err, setErr] = useState('')
  const sess = useSession()
  const load = useCallback(() => get<Ticket>('ticket', { id }).then(setTk).catch((e) => { if (e instanceof ApiError && e.status === 401) location.href = url('login.php'); else setErr(e.message) }), [id])
  useEffect(() => { load() }, [load])
  if (err) return <div className="msg-page"><p>{err}</p><p><Link to="tickets.php">{t('Back to the tickets')}</Link></p></div>
  if (!tk) return <Spinner />
  return (
    <>
      {tk.offerAccount && (
        <div id="msg_info">
          <i className="icon-compass icon-2x pull-left" />
          <strong>{t('Looking for your other tickets?')}</strong><br />
          <Link to={`login.php?e=${encodeURIComponent(sess.user?.email ?? '')}`}>{t('Sign In')}</Link> {t('or')} <Link to="account.php?do=create">{t('register for an account')}</Link> {t('for the best experience on our help desk.')}
        </div>
      )}
      <div className="ticket-detail-container">
        <div className="ticket-header-row">
          <h1>
            <a href="#reload" title={t('Reload')} className="refresh-link" onClick={(e) => { e.preventDefault(); load() }}><i className="icon-refresh" /></a>
            <span className="ticket-subject">{tk.subject}</span> <span className="ticket-number">#{tk.number}</span>
          </h1>
          <div className="ticket-actions">
            <a className="action-button" href={tk.pdf} title={t('Print')}><i className="icon-print" /></a>
            {tk.canEdit && <Link to={`tickets.php?a=edit&id=${tk.id}`} className="action-button" title={t('Edit')}><i className="icon-edit" /></Link>}
          </div>
        </div>
        <div className="ticket-info-grid">
          <div className="info-card">
            <h3>{t('Basic Ticket Information')}</h3>
            <div className="info-row"><span className="info-label">{t('Ticket Status')}:</span><span className="info-value">{tk.status}</span></div>
            <div className="info-row"><span className="info-label">{t('Department')}:</span><span className="info-value">{tk.dept}</span></div>
            <div className="info-row"><span className="info-label">{t('Create Date')}:</span><span className="info-value">{tk.created}</span></div>
          </div>
          <div className="info-card">
            <h3>{t('User Information')}</h3>
            <div className="info-row"><span className="info-label">{t('Name')}:</span><span className="info-value">{tk.name}</span></div>
            <div className="info-row"><span className="info-label">{t('Email')}:</span><span className="info-value">{tk.email}</span></div>
            <div className="info-row"><span className="info-label">{t('Phone')}:</span><span className="info-value">{tk.phone}</span></div>
          </div>
        </div>
        {tk.sections.map((s) => (
          <table key={s.title} className="custom-data" cellSpacing={0} cellPadding={4} width="100%">
            <tbody>
              <tr><td colSpan={2} className="headline flush-left">{s.title}</td></tr>
              {s.rows.map((r) => <tr key={r.label}><th>{r.label}:</th><td><Raw html={r.html} /></td></tr>)}
            </tbody>
          </table>
        ))}
      </div>
      <br />
      <div className="ticket-detail-container">
        <div id="ticketThread">
          {tk.thread.length === 0 && <p><em>{t('No entries have been posted to this thread.')}</em></p>}
          {tk.thread.map((e) => e.kind === 'event'
            ? <div key={`e${e.id}`} className="thread-event"><span className="faded description"><Raw html={e.html} /></span></div>
            : <div key={e.id} id={`thread-entry-${e.id}`}><ThreadEntry e={e} /></div>)}
        </div>
        <div className="clear" style={{ paddingBottom: 10 }} />
        {tk.mergedInto > 0 && <div className="warning-banner">{t('This Ticket is Merged into another Ticket. Please go to the')} <Link to={`tickets.php?id=${tk.mergedInto}`}>{t('Parent')}</Link> {t('to reply.')}</div>}
        {tk.closedFinal && <div className="warning-banner">{t('This ticket is marked as closed and cannot be reopened.')}</div>}
        {tk.canReply && <Reply tk={tk} onDone={setTk} />}
      </div>
    </>
  )
}

function Reply({ tk, onDone }: { tk: Ticket; onDone: (t: Ticket) => void }) {
  const [html, setHtml] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [n, setN] = useState(0)
  const notify = useNotify()
  const empty = !html.replace(/<[^>]*>/g, '').trim() && !files.length
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (empty) { notify('err', t('Message cannot be empty. Please enter a message before submitting.')); return }
    setBusy(true); setErrors({}); setMessage('')
    try {
      const r = await post<{ ticket: Ticket; message: string }>('reply', tk.richText ? { id: tk.id, html } : { id: tk.id, text: html }, files)
      onDone(r.ticket)
      notify('ok', r.message)
      setHtml(''); setFiles([]); setN(n + 1)
    } catch (x) {
      if (x instanceof ApiError) { setErrors(x.errors); setMessage(x.message) } else setMessage(t('Something went wrong'))
    } finally { setBusy(false) }
  }
  return (
    <form id="reply" onSubmit={submit}>
      <h2>{t('Post a Reply')}</h2>
      <Errors errors={errors} message={message} />
      <p><em>{t('To best assist you, we request that you be specific and detailed')}</em> <span className="error">*&nbsp;{errors.message}</span></p>
      <Message key={n} rich={tk.richText} html={html} onChange={setHtml} label={t('Message')} placeholder={t('Write your reply…')} />
      {tk.files.enabled && <Attach files={files} setFiles={setFiles} max={tk.files.max} types={tk.files.types} />}
      {tk.reopens && <div className="warning-banner">{t('Ticket will be reopened on message post')}</div>}
      <p style={{ textAlign: 'center' }}>
        <input type="submit" value={t('Post Reply')} disabled={busy} />{' '}
        <input type="button" value={t('Cancel')} onClick={() => history.back()} />
      </p>
    </form>
  )
}

// ---- the owner changes the details of a ticket
export function TicketEdit({ id }: { id: number }) {
  const [d, setD] = useState<{ number: string; groups: Group[] } | null>(null)
  const [vals, setVals] = useState<Record<string, string | boolean | string[]>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const notify = useNotify()
  useEffect(() => {
    get<{ number: string; groups: Group[] }>('ticketedit', { id }).then((x) => { setD(x); setVals(startValues(x.groups.flatMap((g) => g.fields))) }).catch((e) => setMessage(e.message))
  }, [id])
  if (message && !d) return <div className="msg-page"><p>{message}</p></div>
  if (!d) return <Spinner />
  const save = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErrors({}); setMessage('')
    try {
      await post('ticketedit', { id, fields: vals, ...botCheck(d.groups.flatMap((g) => g.fields), vals) })
      notify('ok', t('Ticket updated'))
      go(url(`tickets.php?id=${id}`))
    } catch (x) {
      resetBotCheck()
      if (x instanceof ApiError) { setErrors(x.errors); setMessage(x.message) } else setMessage(t('Something went wrong'))
    } finally { setBusy(false) }
  }
  return (
    <form onSubmit={save} className="profile-form" style={{ maxWidth: 800, margin: '0 auto' }}>
      <h1>{t('Editing Ticket #%s', d.number)}</h1>
      <Errors errors={errors} message={message} />
      {d.groups.map((g) => (
        <div key={g.title} className="form-section">
          <h3>{g.title}</h3>
          {g.fields.map((f) => <Field key={f.id} f={f} value={vals[f.id]} error={errors[f.id]} onChange={(v) => setVals({ ...vals, [f.id]: v })} />)}
        </div>
      ))}
      <hr />
      <p style={{ textAlign: 'center' }}>
        <input type="submit" value={t('Update')} disabled={busy} />{' '}
        <input type="button" value={t('Cancel')} onClick={() => go(url(`tickets.php?id=${id}`))} />
      </p>
    </form>
  )
}
