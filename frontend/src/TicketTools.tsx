// Referrals, editing a message and the extra bulk actions. Only offered with a Django session.
import { useEffect, useState } from 'react'
import { Dialog } from './Actions'
import { announceChange, fetchDepts, type Row, type Ticket } from './api'
import { AuthError } from './django'
import { t, tn } from './i18n'
import RichEditor from './RichEditor'
import * as dj from './tickets'

const reason = (e: unknown) => {
  if (e instanceof AuthError) location.href = '/scp/login.php'
  return e instanceof Error ? e.message : t('Something went wrong')
}

export function ReferDialog({ tk, onClose }: { tk: Ticket; onClose: () => void }) {
  const [data, setData] = useState<dj.Referrals | null>(null)
  const [kind, setKind] = useState<dj.ReferralKind>('staff')
  const [target, setTarget] = useState(0)
  const [comments, setComments] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { dj.referrals(tk.id).then(setData).catch((e) => setError(reason(e))) }, [tk.id])

  async function run(job: () => Promise<unknown>) {
    setBusy(true)
    setError('')
    try {
      await job()
      setData(await dj.referrals(tk.id))
      announceChange()
    } catch (e) { setError(reason(e)) } finally { setBusy(false) }
  }

  const kinds = { staff: t('Agent'), team: t('Team'), department: t('Department') }
  return (
    <Dialog title={t('Refer')} onClose={onClose}>
      {data && data.results.length > 0 && (
        <ul className="reflist">
          {data.results.map((r) => (
            <li key={r.id}><span>{r.name} <small>{kinds[r.type]}</small></span>
              <button type="button" className="link" disabled={busy} onClick={() => run(() => dj.removeReferral(tk.id, r.id))}>{t('Remove')}</button>
            </li>
          ))}
        </ul>
      )}
      <label className="dfield">
        <span>{t('Refer to')}</span>
        <select value={kind} onChange={(e) => { setKind(e.target.value as dj.ReferralKind); setTarget(0) }}>
          {Object.entries(kinds).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
      </label>
      <label className="dfield">
        <span>{kinds[kind]}</span>
        <select value={target} onChange={(e) => setTarget(Number(e.target.value))}>
          <option value={0}>{t('Select')}</option>
          {data?.targets[kind].map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
      </label>
      <label className="dfield">
        <span>{t('Internal note (optional)')}</span>
        <textarea rows={3} value={comments} onChange={(e) => setComments(e.target.value)} />
      </label>
      {error && <div className="state err" role="alert">{error}</div>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Close')}</button>
        <button type="button" className="send" disabled={busy || !target}
          onClick={() => run(async () => { await dj.refer(tk.id, kind, target, comments); setTarget(0); setComments('') })}>{t('Refer')}</button>
      </div>
    </Dialog>
  )
}

export function EditDialog({ base, entry, onClose }: { base: string; entry: number; onClose: () => void }) {
  const [src, setSrc] = useState<dj.EntrySource | null>(null)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [signature, setSignature] = useState<'none' | 'mine' | 'dept'>('none')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    dj.entrySource(base, entry).then((s) => { setSrc(s); setTitle(s.title); setBody(s.body) }).catch((e) => setError(reason(e)))
  }, [base, entry])

  async function save(resend: boolean) {
    setBusy(true)
    setError('')
    try {
      await dj.saveEntry(base, entry, { title, body, resend, signature })
      announceChange()
      onClose()
    } catch (e) { setError(reason(e)); setBusy(false) }
  }

  return (
    <Dialog title={t('Edit message')} onClose={onClose}>
      {src && (
        <>
          <label className="dfield"><span>{t('Title')}</span><input value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} /></label>
          {src.format === 'html'
            ? <RichEditor initial={src.body} onChange={setBody} placeholder="" disabled={busy} label={t('Message')} />
            : <label className="dfield"><span>{t('Message')}</span><textarea rows={8} value={body} disabled={busy} onChange={(e) => setBody(e.target.value)} /></label>}
          {src.can_resend && (
            <label className="dfield">
              <span>{t('Signature when sending again')}</span>
              <select value={signature} onChange={(e) => setSignature(e.target.value as 'none' | 'mine' | 'dept')}>
                <option value="none">{t('None')}</option>
                <option value="mine">{t('My Signature')}</option>
                <option value="dept">{t('Department Signature')}</option>
              </select>
            </label>
          )}
          {src.history.length > 0 && (
            <details className="history">
              <summary>{t('Earlier versions')}</summary>
              {src.history.map((h, i) => (
                <div key={i} className="entry-body">
                  {h.format === 'html' ? <div dangerouslySetInnerHTML={{ __html: h.body }} /> : <p style={{ whiteSpace: 'pre-wrap' }}>{h.body}</p>}
                </div>
              ))}
            </details>
          )}
        </>
      )}
      {error && <div className="state err" role="alert">{error}</div>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        {src?.can_resend && <button type="button" className="btn" disabled={busy} onClick={() => save(true)}>{t('Save and send again')}</button>}
        <button type="button" className="send" disabled={busy || !src} onClick={() => save(false)}>{t('Save')}</button>
      </div>
    </Dialog>
  )
}

export function BulkMore({ rows, disabled, onDone, onGone, say }: { rows: Row[]; disabled: boolean; onDone: () => void; onGone: () => void; say: (text: string) => void }) {
  const [dialog, setDialog] = useState<'transfer' | 'delete' | 'merge' | null>(null)
  const [depts, setDepts] = useState<{ id: number; name: string }[]>([])
  const [dept, setDept] = useState(0)
  const [refer, setRefer] = useState(false)
  const [comments, setComments] = useState('')
  const [parent, setParent] = useState(0)
  const [mode, setMode] = useState<'combine' | 'separate' | 'link'>('combine')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const ids = rows.map((r) => r.id)

  function open(which: 'transfer' | 'delete' | 'merge') {
    setError('')
    setDialog(which)
    setParent(ids[0])
    if (which === 'transfer') fetchDepts().then((d) => { setDepts(d); setDept((cur) => cur || d[0]?.id || 0) }).catch(() => {})
  }

  async function run(job: () => Promise<string>) {
    setBusy(true)
    setError('')
    try {
      say(await job())
      setDialog(null)
      onDone()
      if (dialog === 'delete') onGone()
    } catch (e) { setError(reason(e)) } finally { setBusy(false) }
  }

  const many = async (body: dj.BulkExtra) => {
    const r = await dj.bulkMore(ids, body)
    return r.failed.length
      ? t('%1$s changed, %2$s failed: %3$s', r.done, r.failed.length, r.failed.map((f) => `#${f.number} ${f.message}`).join('; '))
      : t('Tickets changed: %s', r.done)
  }

  const join = async () => {
    await dj.merge(parent, mode, rows.filter((r) => r.id !== parent).map((r) => r.number), false)
    return t('Tickets changed: %s', rows.length)
  }

  const foot = (label: string, job: () => Promise<string>, danger = false, off = false) => (
    <>
      {error && <div className="state err" role="alert">{error}</div>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={() => setDialog(null)}>{t('Cancel')}</button>
        <button type="button" className={danger ? 'send danger' : 'send'} disabled={busy || off} onClick={() => run(job)}>{busy ? t('Working…') : label}</button>
      </div>
    </>
  )

  return (
    <>
      <button type="button" className="btn" disabled={disabled} onClick={() => open('transfer')}>{t('Transfer')}…</button>
      <button type="button" className="btn" disabled={disabled || rows.length < 2} onClick={() => open('merge')}>{t('Merge or link')}…</button>
      <button type="button" className="btn danger" disabled={disabled} onClick={() => open('delete')}>{t('Delete')}…</button>

      {dialog === 'transfer' && (
        <Dialog title={t('Transfer')} onClose={() => setDialog(null)}>
          <label className="dfield"><span>{t('Department')}</span>
            <select value={dept} onChange={(e) => setDept(Number(e.target.value))}>{depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
          </label>
          <label className="dfield"><span>{t('Optional reason for the transfer')}</span><textarea rows={3} value={comments} onChange={(e) => setComments(e.target.value)} /></label>
          <label className="dcheck"><input type="checkbox" checked={refer} onChange={(e) => setRefer(e.target.checked)} /> {t('Maintain referral access to current department')}</label>
          {foot(t('Transfer'), () => many({ department: dept, refer, comments }), false, !dept)}
        </Dialog>
      )}
      {dialog === 'delete' && (
        <Dialog title={t('Delete')} onClose={() => setDialog(null)}>
          <p>{tn('Delete %s selected ticket? This cannot be undone.', 'Delete %s selected tickets? This cannot be undone.', rows.length)}</p>
          {foot(t('Delete'), () => many({ delete: true }), true)}
        </Dialog>
      )}
      {dialog === 'merge' && (
        <Dialog title={t('Merge or link')} onClose={() => setDialog(null)}>
          <label className="dfield"><span>{t('Main ticket')}</span>
            <select value={parent} onChange={(e) => setParent(Number(e.target.value))}>{rows.map((r) => <option key={r.id} value={r.id}>#{r.number} {r.subject}</option>)}</select>
          </label>
          <label className="dfield"><span>{t('How')}</span>
            <select value={mode} onChange={(e) => setMode(e.target.value as 'combine' | 'separate' | 'link')}>
              <option value="combine">{t('Merge the conversations')}</option>
              <option value="separate">{t('Merge, keep conversations apart')}</option>
              <option value="link">{t('Link only')}</option>
            </select>
          </label>
          {foot(t('Merge or link'), join)}
        </Dialog>
      )}
    </>
  )
}
