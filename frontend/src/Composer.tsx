import { t } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { postEntry, fetchCanned, fetchOptions, fetchReplyOptions, AuthError, type Entry, type Options, type ReplyOptions, type Ticket } from './api'
import RichEditor from './RichEditor'
import { live } from './django'
import { draft, saveDraft, type DraftKind } from './tickets'

type Kind = 'reply' | 'note'
type ReplyTo = 'all' | 'user' | 'none'

export const size = (n: number) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB')

const visible = (html: string) => html.replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').trim()

export default function Composer({ ticket, onPosted }: { ticket: Ticket; onPosted: (e: Entry) => void }) {
  const [kind, setKind] = useState<Kind>(ticket.can.reply ? 'reply' : 'note')
  const [text, setText] = useState('')
  const [rev, setRev] = useState(0) // changes when the text is set from outside (canned response, reset)
  const [replyTo, setReplyTo] = useState<ReplyTo>('all')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [ro, setRo] = useState<ReplyOptions | null>(null)
  const [opts, setOpts] = useState<Options | null>(null)
  const [signature, setSignature] = useState<'none' | 'mine' | 'dept'>('none')
  const [statusId, setStatusId] = useState<number | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const typed = useRef(false)
  const pending = useRef<number | undefined>(undefined)
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    let live = true
    fetchReplyOptions(ticket.id).then((o) => {
      if (!live) return
      setRo(o)
      const d = o.defaultSignature
      setSignature((d === 'mine' && o.signatures.mine) || (d === 'dept' && o.signatures.dept) ? (d as 'mine' | 'dept') : 'none')
    }).catch(() => {})
    fetchOptions(ticket.id).then((o) => live && setOpts(o)).catch(() => {})
    return () => { live = false }
  }, [ticket.id])

  const box: DraftKind = kind === 'reply' ? 'response' : 'note'

  useEffect(() => {
    if (!live()) return
    let on = true
    const order: DraftKind[] = ticket.can.reply ? ['response', 'note'] : ['note']
    Promise.all(order.map((k) => draft(ticket.id, k))).then((found) => {
      const i = found.findIndex((x) => x)
      if (!on || i < 0 || typed.current) return
      setKind(order[i] === 'response' ? 'reply' : 'note')
      setText(found[i])
      setRev((n) => n + 1)
    }).catch(() => {})
    return () => { on = false }
  }, [ticket.id, ticket.can.reply])

  useEffect(() => {
    if (!typed.current || !live()) return
    pending.current = window.setTimeout(() => {
      saveDraft(ticket.id, box, text).then(() => setSaved(!!text)).catch(() => {})
    }, 1500)
    return () => window.clearTimeout(pending.current)
  }, [ticket.id, box, text])

  const write = (value: string) => {
    typed.current = true
    setSaved(false)
    setText(value)
  }

  const rich = !!ro?.richText
  const empty = rich ? !visible(text) && !/<img/i.test(text) : !text.trim()
  const currentStatus = statusId ?? ticket.statusId

  async function insertCanned(cid: number) {
    try {
      const r = await fetchCanned(ticket.id, cid)
      typed.current = true
      setText((old) => (rich ? old + r.html : old ? old + '\n\n' + r.text : r.text))
      setRev((n) => n + 1)
    } catch (e) {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    }
  }

  async function send() {
    if (empty || busy) return
    setBusy(true)
    setError('')
    window.clearTimeout(pending.current)
    try {
      const entry = await postEntry(ticket.csrf, {
        id: ticket.id,
        kind,
        text: rich ? visible(text) : text,
        html: rich ? text : undefined,
        replyTo: kind === 'reply' ? replyTo : undefined,
        statusId: kind === 'reply' && currentStatus !== ticket.statusId ? currentStatus ?? undefined : undefined,
        signature: kind === 'reply' ? signature : undefined,
      }, files)
      onPosted(entry)
      typed.current = false
      setSaved(false)
      setText('')
      setRev((n) => n + 1)
      setFiles([])
      setStatusId(null)
    } catch (e) {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    } finally {
      setBusy(false)
    }
  }

  const who = ticket.requester.name || ticket.requester.email
  const placeholder = kind === 'reply' ? t('Write a reply to %s…', who) : t('Write a note only agents can see…')
  const sigHtml = kind === 'reply' && signature !== 'none' ? ro?.signatures[signature] : ''
  const replyStatuses = (opts?.statuses ?? []).filter((s) => s.state === 'open' || ticket.can.close)
  return (
    <section className={`composer ${kind}`} onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') send() }}>
      <div className="tabs" role="tablist">
        {ticket.can.reply && (
          <button role="tab" aria-selected={kind === 'reply'} className={kind === 'reply' ? 'on' : ''} onClick={() => setKind('reply')}>{t('Post reply')}</button>
        )}
        <button role="tab" aria-selected={kind === 'note'} className={kind === 'note' ? 'on' : ''} onClick={() => setKind('note')}>{t('Internal note')}</button>
      </div>
      {kind === 'reply' && ro && ro.canned.length > 0 && (
        <div className="canned">
          <select value="" disabled={busy} aria-label={t('Canned response')} onChange={(e) => e.target.value && insertCanned(Number(e.target.value))}>
            <option value="">{t('Insert a canned response…')}</option>
            {ro.canned.map((c) => <option key={c.id} value={c.id}>{c.title}</option>)}
          </select>
        </div>
      )}
      {rich ? (
        <RichEditor key={`${kind}-${rev}`} initial={text} onChange={write} placeholder={placeholder} disabled={busy} label={kind === 'reply' ? t('Reply') : t('Internal note')} />
      ) : (
        <textarea
          key={`${kind}-${rev}`}
          value={text}
          onChange={(e) => write(e.target.value)}
          placeholder={placeholder}
          rows={6}
          disabled={busy}
          aria-label={kind === 'reply' ? t('Reply') : t('Internal note')}
        />
      )}
      {sigHtml && <div className="sigprev" dangerouslySetInnerHTML={{ __html: sigHtml }} />}
      {files.length > 0 && (
        <ul className="picked">
          {files.map((f, i) => (
            <li key={i}>📎 {f.name} <small>({size(f.size)})</small>
              <button type="button" aria-label={t('Remove %s', f.name)} onClick={() => setFiles(files.filter((_, j) => j !== i))}>×</button>
            </li>
          ))}
        </ul>
      )}
      {error && <div className="state err" role="alert">{error}</div>}
      <div className="composer-foot">
        <input ref={picker} type="file" multiple hidden onChange={(e) => { setFiles([...files, ...Array.from(e.target.files ?? [])]); e.target.value = '' }} />
        <button type="button" className="attach" onClick={() => picker.current?.click()} disabled={busy}>📎 {t('Attach files')}</button>
        {saved && <small className="drafted" role="status">{t('Draft saved')}</small>}
        {kind === 'reply' ? (
          <>
            <label>
              {t('Send to')}{' '}
              <select value={replyTo} onChange={(e) => setReplyTo(e.target.value as ReplyTo)}>
                <option value="all">{t('Requester and collaborators')}</option>
                <option value="user">{t('Requester only')}</option>
                <option value="none">{t('Nobody (no email)')}</option>
              </select>
            </label>
            {ro && (ro.signatures.mine || ro.signatures.dept) && (
              <label>
                {t('Signature')}{' '}
                <select value={signature} onChange={(e) => setSignature(e.target.value as 'none' | 'mine' | 'dept')}>
                  <option value="none">{t('None')}</option>
                  {ro.signatures.mine && <option value="mine">{t('My Signature')}</option>}
                  {ro.signatures.dept && <option value="dept">{t('Department Signature')}</option>}
                </select>
              </label>
            )}
            {replyStatuses.length > 0 && currentStatus !== null && (
              <label>
                {t('Ticket Status')}{' '}
                <select value={currentStatus} onChange={(e) => setStatusId(Number(e.target.value))}>
                  {replyStatuses.map((s) => <option key={s.id} value={s.id}>{s.name}{s.id === ticket.statusId ? ' (' + t('current') + ')' : ''}</option>)}
                </select>
              </label>
            )}
          </>
        ) : (
          <span className="hint">{t('Notes are never emailed to the requester.')}</span>
        )}
        <span className="spacer" />
        <span className="hint">{t('Ctrl/⌘ + Enter')}</span>
        <button className="send" onClick={send} disabled={busy || empty}>
          {busy ? t('Posting…') : kind === 'reply' ? t('Post reply') : t('Post note')}
        </button>
      </div>
    </section>
  )
}
