import { FilesInput } from './FilesInput'
import { useEffect, useState } from 'react'
import { actTask, AuthError, createTask, deleteTask, fetchDepts, fetchEntrySeed, fetchOptions, fetchTask, fetchTaskFields, postTask, saveTaskFields, taskPrintUrl, type FieldInfo, type Options, type TaskPage, type Ticket } from './api'
import { Dialog } from './Actions'
import { EditDialog } from './TicketTools'
import { t } from './i18n'
import { SkPage } from './Skeleton'

// a task of a ticket (id > 0), or the form for a new one (id 0): opened over the ticket page
export default function TaskDialog({ id, ticket, onClose, onChanged }: { id: number; ticket: Ticket; onClose: () => void; onChanged: () => void }) {
  return id ? <TaskView id={id} onClose={onClose} onChanged={onChanged} /> : <NewTask ticket={ticket} csrf={ticket.csrf} onClose={onClose} onChanged={() => onChanged()} />
}

function useFail(setError: (m: string) => void) {
  return (e: unknown) => {
    if (e instanceof AuthError) location.href = '/scp/login.php'
    else setError(e instanceof Error ? e.message : t('Something went wrong'))
  }
}

// ticket null: a task of its own, which needs a department
export function NewTask({ ticket, csrf, from, onClose, onChanged }: { ticket: Ticket | null; csrf: string; from?: number; onClose: () => void; onChanged: (id: number) => void }) {
  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [assignee, setAssignee] = useState('')
  const [due, setDue] = useState('')
  const [opts, setOpts] = useState<Options | null>(null)
  const [depts, setDepts] = useState<{ id: number; name: string }[]>([])
  const [dept, setDept] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const fail = useFail(setError)
  useEffect(() => {
    if (from) fetchEntrySeed(from).then((s) => { if (s) setText(s.text.trim()) }).catch(fail)
  }, [from]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    fetchOptions().then(setOpts).catch(() => {})
    if (!ticket) fetchDepts().then((d) => { setDepts(d); setDept(d[0]?.id ?? 0) }).catch(() => {})
  }, [ticket])

  async function save() {
    setBusy(true); setError('')
    try {
      const r = await createTask(csrf, { ticket: ticket?.id, deptId: ticket ? undefined : dept, title: title.trim(), description: text.trim(), assignee: assignee || undefined, duedate: due ? due.replace('T', ' ') : undefined, from_entry: from })
      onChanged(r.id); onClose()
    } catch (e) { fail(e) } finally { setBusy(false) }
  }
  return (
    <Dialog title={t('Add New Task')} onClose={onClose}>
      {!ticket && <label className="dfield"><span>{t('Department')}</span><select value={dept} onChange={(e) => setDept(Number(e.target.value))}>{depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></label>}
      <label className="dfield"><span>{t('Title')}</span><input type="text" autoFocus value={title} onChange={(e) => setTitle(e.target.value)} /></label>
      <label className="dfield"><span>{t('Description')}</span><textarea rows={5} value={text} onChange={(e) => setText(e.target.value)} /></label>
      <label className="dfield"><span>{t('Assignee')}</span>
        <select value={assignee} onChange={(e) => setAssignee(e.target.value)}>
          <option value="">— {t('Unassigned')} —</option>
          {opts && opts.agents.length > 0 && <optgroup label={t('Agents')}>{opts.agents.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
          {opts && opts.teams.length > 0 && <optgroup label={t('Teams')}>{opts.teams.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
        </select>
      </label>
      <label className="dfield"><span>{t('Due Date')}</span><input type="datetime-local" value={due} onChange={(e) => setDue(e.target.value)} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !title.trim() || !text.trim() || (!ticket && !dept)} onClick={save}>{busy ? t('Working…') : t('Create Task')}</button>
      </div>
    </Dialog>
  )
}

export function TaskView({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const [task, setTask] = useState<TaskPage | null>(null)
  const [editing, setEditing] = useState(0)
  const [opts, setOpts] = useState<Options | null>(null)
  const [kind, setKind] = useState<'reply' | 'note'>('note')
  const [text, setText] = useState('')
  const [close, setClose] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [sub, setSub] = useState<null | 'edit' | 'transfer' | 'delete'>(null)
  const fail = useFail(setError)

  useEffect(() => {
    fetchTask(id).then(setTask).catch(fail)
    fetchOptions().then(setOpts).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])

  async function run(p: () => Promise<TaskPage>) {
    setBusy(true); setError('')
    try { setTask(await p()); onChanged(); return true } catch (e) { fail(e); return false } finally { setBusy(false) }
  }
  async function send() {
    if (!task) return
    const ok = await run(() => postTask(task.csrf, { id: task.id, kind, text, status: close ? (task.open ? 'closed' : undefined) : undefined }))
    if (ok) { setText(''); setClose(false) }
  }

  return (
    <Dialog title={task ? `${t('Task')} #${task.number}` : t('Task')} onClose={onClose}>
      {!task && !error && <SkPage />}
      {error && <p className="error" role="alert">{error}</p>}
      {task && (
        <div className="taskview">
          <h3>{task.title} <span className={`badge ${task.open ? 'open' : 'closed'}`}>{task.status}</span>{task.overdue && <span className="badge overdue">{t('Overdue')}</span>}</h3>
          <dl className="taskmeta">
            <dt>{t('Department')}</dt><dd>{task.department}</dd>
            <dt>{t('Assignee')}</dt><dd>{task.assignee ?? t('Unassigned')}</dd>
            <dt>{t('Created')}</dt><dd>{task.created}</dd>
            {task.due && <><dt>{t('Due Date')}</dt><dd>{task.due}</dd></>}
            {task.closed && <><dt>{t('Closed')}</dt><dd>{task.closed}</dd></>}
          </dl>
          <div className="row">
            {task.can.assign && opts && task.open && (
              <select aria-label={t('Assign')} value="" disabled={busy} onChange={(e) => e.target.value && run(() => actTask(task.csrf, { id: task.id, action: 'assign', assignee: e.target.value }))}>
                <option value="">{t('Assign to…')}</option>
                <optgroup label={t('Agents')}>{opts.agents.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>
                {opts.teams.length > 0 && <optgroup label={t('Teams')}>{opts.teams.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
              </select>
            )}
            {task.open && task.can.close && <button className="btn" disabled={busy} onClick={() => run(() => actTask(task.csrf, { id: task.id, action: 'close' }))}>{t('Close')}</button>}
            {!task.open && task.can.reopen && <button className="btn" disabled={busy} onClick={() => run(() => actTask(task.csrf, { id: task.id, action: 'reopen' }))}>{t('Reopen')}</button>}
            {task.open && task.can.assign && !task.assigned && <button className="btn" disabled={busy} onClick={() => run(() => actTask(task.csrf, { id: task.id, action: 'claim' }))}>{t('Claim')}</button>}
            {task.can.edit && <button className="btn" disabled={busy} onClick={() => setSub('edit')}>{t('Edit')}</button>}
            {task.can.transfer && <button className="btn" disabled={busy} onClick={() => setSub('transfer')}>{t('Transfer')}</button>}
            <a className="btn" href={taskPrintUrl(task.id)}>{t('Print')}</a>
            {task.can.delete && <button className="btn danger" disabled={busy} onClick={() => setSub('delete')}>{t('Delete')}…</button>}
          </div>
          {task.ticket && <p className="muted">{t('Ticket')}: <a href={`#/ticket/${task.ticket.id}`} onClick={onClose}>#{task.ticket.number}</a></p>}
          <div className="taskthread">
            {task.thread.map((e) => (
              <article key={e.id} className={`entry ${e.type}`}>
                <header><strong>{e.poster}</strong><span className="kind">{e.type === 'note' ? t('Internal note') : e.type === 'response' ? t('Reply') : ''}</span><span className="when">{e.created}</span>{e.editable && <button type="button" className="link" onClick={() => setEditing(e.id)}>{t('Edit')}</button>}</header>
                <div className="entry-body" dangerouslySetInnerHTML={{ __html: e.html }} />
                {e.files.length > 0 && <ul className="files">{e.files.map((f, i) => <li key={i}><a href={f.url} target="_blank" rel="noopener">📎 {f.name}</a></li>)}</ul>}
              </article>
            ))}
          </div>
          <div className="taskcomposer">
            <div className="row">
              <label><input type="radio" checked={kind === 'note'} onChange={() => setKind('note')} /> {t('Internal note')}</label>
              {task.can.reply && <label><input type="radio" checked={kind === 'reply'} onChange={() => setKind('reply')} /> {t('Reply')}</label>}
            </div>
            <textarea rows={4} value={text} onChange={(e) => setText(e.target.value)} aria-label={t('Message')} />
            <div className="row">
              {task.open && task.can.close && <label><input type="checkbox" checked={close} onChange={(e) => setClose(e.target.checked)} /> {t('Close the task')}</label>}
              <span className="spacer" />
              <button type="button" className="send" disabled={busy || !text.trim()} onClick={send}>{busy ? t('Working…') : kind === 'reply' ? t('Post Reply') : t('Post Internal Note')}</button>
            </div>
          </div>
        </div>
      )}
      {editing > 0 && <EditDialog base={`/tasks/${id}`} entry={editing} onClose={() => { setEditing(0); fetchTask(id).then(setTask).catch(fail) }} />}
      {sub === 'edit' && task && <EditTask task={task} onClose={() => setSub(null)} onSaved={(tk) => { setTask(tk); setSub(null); onChanged() }} />}
      {sub === 'transfer' && task && <TransferTask task={task} onClose={() => setSub(null)} onSaved={(tk) => { setTask(tk); setSub(null); onChanged() }} />}
      {sub === 'delete' && task && <DeleteTask task={task} onClose={() => setSub(null)} onDeleted={() => { onChanged(); onClose() }} />}
    </Dialog>
  )
}

function EditTask({ task, onClose, onSaved }: { task: TaskPage; onClose: () => void; onSaved: (t: TaskPage) => void }) {
  const [groups, setGroups] = useState<{ title: string; fields: FieldInfo[] }[] | null>(null)
  const [vals, setVals] = useState<Record<string, string | string[]>>({})
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const fail = useFail(setError)
  useEffect(() => {
    fetchTaskFields(task.id).then((d) => {
      setGroups(d.groups)
      const v: Record<string, string | string[]> = {}
      for (const g of d.groups) for (const f of g.fields) v[f.key] = f.kind === 'file' ? (f.value as string[]) : typeof f.value === 'string' ? f.value : Array.isArray(f.value) ? f.value[0] ?? '' : f.value ? '1' : ''
      setVals(v)
    }).catch(fail)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [task.id])
  async function save() {
    setBusy(true); setError('')
    try { onSaved(await saveTaskFields(task.csrf, task.id, vals, note)) } catch (e) { fail(e); setBusy(false) }
  }
  return (
    <Dialog title={`${t('Edit')} ${t('Task')} #${task.number}`} onClose={onClose}>
      {!groups && !error && <SkPage />}
      {groups?.map((g) => g.fields.map((f) => f.kind === 'file' ? (
        <div key={f.key} className="dfield"><span>{f.label}{f.required && ' *'}</span><FilesInput f={f} onChange={(v) => setVals({ ...vals, [f.key]: v })} /></div>
      ) : (
        <label key={f.key} className="dfield"><span>{f.label}{f.required && ' *'}</span>
          {f.kind === 'memo'
            ? <textarea rows={3} value={String(vals[f.key] ?? '')} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} />
            : f.kind === 'choice' && !f.multi
              ? <select value={String(vals[f.key] ?? '')} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })}><option value="">—</option>{f.choices.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}</select>
              : <input type="text" value={String(vals[f.key] ?? '')} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} />}
        </label>
      )))}
      <label className="dfield"><span>{t('Internal note')}</span><textarea rows={3} value={note} placeholder={t('Reason for editing the task (optional)')} onChange={(e) => setNote(e.target.value)} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !groups} onClick={save}>{busy ? t('Working…') : t('Update')}</button>
      </div>
    </Dialog>
  )
}

export function TransferTask({ task, onClose, onSaved }: { task: TaskPage; onClose: () => void; onSaved: (t: TaskPage) => void }) {
  const [depts, setDepts] = useState<{ id: number; name: string }[]>([])
  const [dept, setDept] = useState(0)
  const [comments, setComments] = useState('')
  const [refer, setRefer] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const fail = useFail(setError)
  useEffect(() => { fetchDepts().then((d) => { const o = d.filter((x) => x.id !== task.deptId); setDepts(o); setDept(o[0]?.id ?? 0) }).catch(() => {}) }, [task.deptId])
  async function go() {
    setBusy(true); setError('')
    try { onSaved(await actTask(task.csrf, { id: task.id, action: 'transfer', deptId: dept, refer, comments })) } catch (e) { fail(e); setBusy(false) }
  }
  return (
    <Dialog title={`${t('Transfer')} ${t('Task')} #${task.number}`} onClose={onClose}>
      <label className="dfield"><span>{t('Department')}</span><select value={dept} onChange={(e) => setDept(Number(e.target.value))}>{depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></label>
      <label className="dcheck"><input type="checkbox" checked={refer} onChange={(e) => setRefer(e.target.checked)} /> {t('Maintain referral access to current department')}</label>
      <label className="dfield"><span>{t('Comments')}</span><textarea rows={3} value={comments} placeholder={t('Optional reason for the transfer')} onChange={(e) => setComments(e.target.value)} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !dept} onClick={go}>{busy ? t('Working…') : t('Transfer')}</button>
      </div>
    </Dialog>
  )
}

function DeleteTask({ task, onClose, onDeleted }: { task: TaskPage; onClose: () => void; onDeleted: () => void }) {
  const [comments, setComments] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const fail = useFail(setError)
  async function go() {
    setBusy(true); setError('')
    try { await deleteTask(task.csrf, task.id, comments); onDeleted() } catch (e) { fail(e); setBusy(false) }
  }
  return (
    <Dialog title={`${t('Delete')} ${t('Task')} #${task.number}`} onClose={onClose}>
      <p>{t('Are you sure you want to DELETE this task?')} <strong>{t('Deleted tasks CANNOT be recovered, including any associated attachments.')}</strong></p>
      <label className="dfield"><span>{t('Comments')}</span><textarea rows={2} value={comments} placeholder={t('Optional reason for deleting this task')} onChange={(e) => setComments(e.target.value)} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send danger" disabled={busy} onClick={go}>{busy ? t('Working…') : t('Delete')}</button>
      </div>
    </Dialog>
  )
}
