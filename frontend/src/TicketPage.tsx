import { FileLinks, FilesInput } from './FilesInput'
import { useEffect, useState } from 'react'
import { AuthError, announceChange, changeTicket, fetchFields, fetchOptions, fetchTicket, saveField, type FieldInfo, type FieldsData, type Entry, type Options, type Ticket } from './api'
import Actions from './Actions'
import Relations from './Relations'
import Composer, { size } from './Composer'
import { t, tn } from './i18n'
import { EditDialog } from './TicketTools'
import { NewTask } from './Tasks'
import { SkTicket } from './Skeleton'


function Field({ label, children }: { label: string; children: React.ReactNode }) {
  if (children === null || children === undefined || children === '') return null
  return (
    <div className="field">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function initials(name: string) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join('') || '?'
}

// a round picture, or the initials when there is no picture (or it does not load)
function Avatar({ url, name, size = 28 }: { url: string | null; name: string; size?: number }) {
  const [bad, setBad] = useState(false)
  return url && !bad
    ? <img className="pic" src={url} width={size} height={size} alt="" onError={() => setBad(true)} />
    : <span className="pic ini" style={{ width: size, height: size, fontSize: size * 0.4 }} aria-hidden="true">{initials(name)}</span>
}

function EventLine({ e }: { e: Entry }) {
  return <div className="event"><Avatar url={e.avatar} name={e.poster || '?'} size={18} /><span dangerouslySetInnerHTML={{ __html: e.html }} /></div>
}

function EntryCard({ e, folded, onToggle, onEdit, onTicket, onTask }: { e: Entry; folded: boolean; onToggle: () => void; onEdit: () => void; onTicket?: () => void; onTask?: () => void }) {
  const snippet = e.html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 140)
  return (
    <article className={`entry ${e.type}${folded ? ' folded' : ''}`}>
      <header onClick={onToggle} title={t('Show or hide this message')}>
        <span className="chev">{folded ? '▸' : '▾'}</span>
        <Avatar url={e.avatar} name={e.poster} />
        <strong>{e.poster}</strong>
        <span className="kind">{e.type === 'note' ? t('Internal note') : e.type === 'response' ? t('Reply') : e.type === 'message' ? t('Message') : ''}</span>
        {e.edited && <span className="kind">{t('Edited')}</span>}
        {e.files.length > 0 && <span className="kind">📎 {e.files.length}</span>}
        <span className="when">{e.created}</span>
        {e.editable && !folded && <button type="button" className="link" onClick={(ev) => { ev.stopPropagation(); onEdit() }}>{t('Edit')}</button>}
        {onTicket && !folded && <button type="button" className="link" onClick={(ev) => { ev.stopPropagation(); onTicket() }}>{t('New ticket')}</button>}
        {onTask && !folded && <button type="button" className="link" onClick={(ev) => { ev.stopPropagation(); onTask() }}>{t('New task')}</button>}
        {folded && <span className="snippet">{snippet}</span>}
      </header>
      {!folded && <div className="entry-body" dangerouslySetInnerHTML={{ __html: e.html }} />}
      {!folded && e.files.length > 0 && (
        <ul className="files">
          {e.files.map((f, i) => <li key={i}><a href={f.url} target="_blank" rel="noopener">📎 {f.name}</a> <small>({size(f.size)})</small></li>)}
        </ul>
      )}
    </article>
  )
}

function Controls({ tk, onChange }: { tk: Ticket; onChange: (patch: Partial<Ticket>) => void }) {
  const [opts, setOpts] = useState<Options | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let live = true
    fetchOptions(tk.id).then((o) => live && setOpts(o)).catch(() => {})
    return () => { live = false }
  }, [tk.id])

  async function apply(field: 'status' | 'assignee', value: string) {
    setBusy(true)
    setError('')
    try {
      onChange(await changeTicket(tk.csrf, tk.id, field, value))
      announceChange()
    } catch (e) {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    } finally {
      setBusy(false)
    }
  }

  if (!opts) return null
  const statuses = opts.statuses.filter((s) => tk.can.close || s.state !== 'closed')
  return (
    <div className="controls">
      <label>
        <span>{t('Status')}</span>
        <select value={tk.statusId ?? ''} disabled={busy || !tk.can.status} onChange={(e) => apply('status', e.target.value)}>
          {statuses.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </label>
      <label>
        <span>{t('Assigned to')}</span>
        <select value={tk.assigneeKey} disabled={busy || !tk.can.assign} onChange={(e) => apply('assignee', e.target.value)}>
          <option value="">{t('Unassigned')}</option>
          {tk.assigneeKey && ![...opts.agents, ...opts.teams].some((o) => o.key === tk.assigneeKey) && (
            <option value={tk.assigneeKey}>{tk.assignee}</option>
          )}
          {opts.agents.length > 0 && <optgroup label={t('Agents')}>{opts.agents.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
          {opts.teams.length > 0 && <optgroup label={t('Teams')}>{opts.teams.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
        </select>
      </label>
      {error && <div className="state err" role="alert">{error}</div>}
    </div>
  )
}


// one ticket field: shows the value, and an editor when the agent may change it
function EditableField({ tk, f, onSaved }: { tk: Ticket; f: FieldInfo; onSaved: () => void }) {
  const [editing, setEditing] = useState(false)
  const [val, setVal] = useState<string | boolean | string[]>('')
  const [why, setWhy] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function start() {
    setVal(f.value ?? (f.kind === 'bool' ? false : f.multi ? [] : ''))
    setWhy('')
    setError('')
    setEditing(true)
  }

  async function save() {
    setBusy(true)
    setError('')
    try {
      await saveField(tk.csrf, tk.id, f.key, val, why)
      setEditing(false)
      announceChange()
      onSaved()
    } catch (e) {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    } finally {
      setBusy(false)
    }
  }

  const shown = f.held?.length ? <FileLinks f={f} /> : f.display || '—'
  if (!editing) {
    return (
      <div className="field">
        <dt>{f.label}{f.required && <b className="req" title={t('Required')}> *</b>}</dt>
        <dd className={f.display ? '' : 'faded'}>
          {shown}
          {f.editable && <button className="link-btn" onClick={start} aria-label={`${t('Edit')}: ${f.label}`} title={t('Edit')}>✎</button>}
        </dd>
      </div>
    )
  }
  return (
    <div className="field editing">
      <dt>{f.label}</dt>
      <dd>
        {f.kind === 'file' && <FilesInput f={f} onChange={setVal} />}
        {f.kind === 'memo' && <textarea rows={3} value={String(val)} onChange={(e) => setVal(e.target.value)} />}
        {f.kind === 'text' && <input type="text" value={String(val)} onChange={(e) => setVal(e.target.value)} />}
        {f.kind === 'date' && <input type="datetime-local" value={String(val).replace(' ', 'T')} onChange={(e) => setVal(e.target.value.replace('T', ' '))} />}
        {f.kind === 'bool' && <label className="inline"><input type="checkbox" checked={Boolean(val)} onChange={(e) => setVal(e.target.checked)} /> {t('Yes')}</label>}
        {f.kind === 'choice' && !f.multi && (
          <select value={String(val)} onChange={(e) => setVal(e.target.value)}>
            <option value="">—</option>
            {f.choices.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
          </select>
        )}
        {f.kind === 'choice' && f.multi && (
          <select multiple value={val as string[]} onChange={(e) => setVal(Array.from(e.target.selectedOptions, (o) => o.value))}>
            {f.choices.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
          </select>
        )}
        <input type="text" className="why" placeholder={t('Optional reason for the update')} value={why} onChange={(e) => setWhy(e.target.value)} />
        {error && <div className="state err" role="alert">{error}</div>}
        <div className="row">
          <button className="send" disabled={busy} onClick={save}>{t('Save')}</button>
          <button className="btn" disabled={busy} onClick={() => setEditing(false)}>{t('Cancel')}</button>
        </div>
      </dd>
    </div>
  )
}

// every field of the ticket: the built-in ones and the custom form fields, with inline editing
function Fields({ tk, tick, onSaved }: { tk: Ticket; tick: number; onSaved: () => void }) {
  const [data, setData] = useState<FieldsData | null>(null)
  useEffect(() => {
    let live = true
    fetchFields(tk.id).then((d) => live && setData(d)).catch(() => {})
    return () => { live = false }
  }, [tk.id, tick])
  if (!data) return null
  const core = data.core.filter((f) => f.editable || f.display)
  return (
    <>
      {data.head.some((f) => f.editable) && (
        <dl className="fields">
          {data.head.filter((f) => f.editable).map((f) => <EditableField key={f.key + tick} tk={tk} f={f} onSaved={onSaved} />)}
        </dl>
      )}
      <dl className="fields">
        {core.map((f) => <EditableField key={f.key + tick} tk={tk} f={f} onSaved={onSaved} />)}
      </dl>
      {data.forms.map((form) => (
        <div key={form.title} className="formblock">
          <h3>{form.title}</h3>
          <dl className="fields">{form.fields.map((f) => <EditableField key={f.key + tick} tk={tk} f={f} onSaved={onSaved} />)}</dl>
        </div>
      ))}
    </>
  )
}

export default function TicketPage({ id, embedded = false }: { id: number; embedded?: boolean }) {
  const [tk, setT] = useState<Ticket | null>(null)
  const [error, setError] = useState('')
  const [open, setOpen] = useState<Record<number, boolean>>({})
  const [tick, setTick] = useState(0)
  const [editing, setEditing] = useState(0)
  const [taskFrom, setTaskFrom] = useState(0)

  const entries = (d: Ticket) => d.thread.filter((e) => e.type !== 'event')

  useEffect(() => {
    let live = true
    const fail = (e: unknown) => {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    }
    fetchTicket(id)
      .then((d) => {
        if (!live) return
        setT(d)
        // long conversations: older messages fold, the newest two stay open
        const list = entries(d)
        const keep = list.slice(-2).map((e) => e.id)
        setOpen(Object.fromEntries(list.map((e) => [e.id, list.length < 4 || keep.includes(e.id)])))
      })
      .catch(fail)

    // live refresh: new messages and changes made by others appear on their own
    const refresh = () => {
      fetchTicket(id)
        .then((d) => {
          if (!live) return
          setT((old) => {
            if (!old) return d
            const known = new Set(old.thread.map((e) => e.id))
            const fresh = entries(d).filter((e) => !known.has(e.id))
            if (fresh.length) setOpen((o) => ({ ...o, ...Object.fromEntries(fresh.map((e) => [e.id, true])) }))
            return d
          })
        })
        .catch(() => {})
    }
    const timer = setInterval(() => { if (!document.hidden) refresh() }, 30000)
    // after a change made here (status, assignee, transfer) the conversation shows the new event line
    window.addEventListener('st-changed', refresh)
    return () => { live = false; clearInterval(timer); window.removeEventListener('st-changed', refresh) }
  }, [id])

  return (
    <div className={"ticketpage" + (embedded ? " embedded" : "")}>
      {!embedded && <div className="crumbs"><a href="#/">← {t('Tickets')}</a>{tk && <span> › #{tk.number}</span>}</div>}
      {error && <div className="state err">{error}</div>}
      {!tk && !error && <SkTicket />}
      {tk && (
        <>
          {tk.lock && !tk.lock.mine && <div className="state err lockbar" role="alert">🔒 {t('This ticket is locked by %s', tk.lock.by)} <small>({tn('about %s minute left', 'about %s minutes left', Math.max(1, Math.ceil(tk.lock.seconds / 60)))})</small></div>}
          <section className="tix-head">
            <div className="titles">
              <h1><span className="num">#{tk.number}</span> {tk.subject}</h1>
              <div className="people">
                <span className="chip"><span className="av a">{initials(tk.requester.name ?? '?')}</span>{tk.requester.name}<small>{tk.requester.email}</small></span>
                <span className="sep">|</span>
                <span className="chip"><span className="av b">{tk.assignee ? initials(tk.assignee) : '–'}</span>{tk.assignee ?? t('Unassigned')}</span>
              </div>
            </div>
            <div className="actions">
              {tk.status && <span className={`badge ${tk.state ?? ''}`}>{tk.status}</span>}
              {tk.overdue && <span className="badge overdue">{t('Overdue')}</span>}
              <Actions tk={tk} onChange={(patch) => setT({ ...tk, ...patch })} />
            </div>
          </section>

          <aside className="details">
            <Controls tk={tk} onChange={(patch) => setT({ ...tk, ...patch })} />
            <dl>
              <Field label={t('Department')}>{tk.department}</Field>
              <Field label={t('Created')}>{tk.created}</Field>
              <Field label={t('Last updated')}>{tk.updated}</Field>
            </dl>
            <Fields tk={tk} tick={tick} onSaved={() => { setTick((n) => n + 1); window.dispatchEvent(new Event('st-changed')) }} />
          </aside>

          <Relations tk={tk} tick={tick} onTicket={(patch) => setT((old) => old && ({ ...old, ...patch }))} onChanged={() => setTick((n) => n + 1)} />

          <section className="thread">
            <div className="foldbar">
              <button onClick={() => setOpen(Object.fromEntries(entries(tk).map((e) => [e.id, false])))}>{t('Collapse all')}</button>
              <button onClick={() => setOpen(Object.fromEntries(entries(tk).map((e) => [e.id, true])))}>{t('Expand all')}</button>
            </div>
            {tk.thread.map((e) =>
              e.type === 'event'
                ? <EventLine key={e.id} e={e} />
                : <EntryCard key={e.id} e={e} folded={!open[e.id]} onToggle={() => setOpen({ ...open, [e.id]: !open[e.id] })} onEdit={() => setEditing(e.id)}
                    onTicket={tk.can.new_ticket ? () => { location.hash = `#/new/${e.id}` } : undefined}
                    onTask={tk.can.new_task ? () => setTaskFrom(e.id) : undefined} />
            )}
            {editing > 0 && <EditDialog base={`/tickets/${tk.id}`} entry={editing} onClose={() => setEditing(0)} />}
            {taskFrom > 0 && <NewTask ticket={tk} csrf={tk.csrf} from={taskFrom} onClose={() => setTaskFrom(0)} onChanged={() => { setTick((n) => n + 1); window.dispatchEvent(new Event('st-changed')) }} />}
            <Composer
              ticket={tk}
              onPosted={(e) => {
                setT({ ...tk, thread: [...tk.thread, e] })
                setOpen({ ...open, [e.id]: true })
                // a reply can change the status too: reload the ticket, the list and the counts
                announceChange()
              }}
            />
          </section>
        </>
      )}
    </div>
  )
}
