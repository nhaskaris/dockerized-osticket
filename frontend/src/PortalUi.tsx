import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { t, fileSize } from './i18n'
import RichEditor from './RichEditor'
import { go, subscribe, url, type FormField, type Session } from './capi'

// ---- links inside the portal move without a reload
export function Link({ to, className, children, title, id }: { to: string; className?: string; children: ReactNode; title?: string; id?: string }) {
  return (
    <a href={url(to)} className={className} title={title} id={id} onClick={(e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return
      e.preventDefault()
      go(url(to))
    }}>{children}</a>
  )
}

export function useLoc() {
  const [, set] = useState(0)
  useEffect(() => subscribe(() => set((n) => n + 1)), [])
}

// ---- messages that fade away
type Notify = (kind: 'ok' | 'err' | 'warn', text: string) => void
const ToastCtx = createContext<Notify>(() => undefined)
export const useNotify = () => useContext(ToastCtx)

export function Toasts({ children }: { children: ReactNode }) {
  const [list, setList] = useState<{ id: number; kind: string; text: string }[]>([])
  const next = useRef(1)
  const notify = useCallback<Notify>((kind, text) => {
    const id = next.current++
    setList((l) => [...l, { id, kind, text }])
    setTimeout(() => setList((l) => l.filter((x) => x.id !== id)), 6000)
  }, [])
  return (
    <ToastCtx.Provider value={notify}>
      {children}
      <div className="ptoasts" role="status" aria-live="polite">
        {list.map((x) => <div key={x.id} className={`ptoast ${x.kind}`}>{x.text}</div>)}
      </div>
    </ToastCtx.Provider>
  )
}

export const SessionCtx = createContext<Session | null>(null)
export const useSession = () => useContext(SessionCtx)!

export const Spinner = () => <div className="pspin" role="status" aria-label={t('Loading…')} />

// text the server wrote (page content, an answer): it is already cleaned there
export const Raw = ({ html, className }: { html: string; className?: string }) => <div className={className} dangerouslySetInnerHTML={{ __html: html }} />

// the button that was pressed is far below the banner
const reveal = (el: HTMLElement | null) => el?.scrollIntoView({ behavior: 'smooth', block: 'center' })

export function Errors({ errors, message }: { errors?: Record<string, string>; message?: string }) {
  const list = Object.values(errors ?? {}).filter(Boolean)
  if (!message && !list.length) return null
  return (
    <div className="error-banner" role="alert" ref={reveal}>
      <i className="icon-warning-sign" /> <strong>{message || t('Please correct the following errors:')}</strong>
      {list.length > 0 && list.join(' ') !== message && <ul>{[...new Set(list)].filter((m) => m !== message).map((m) => <li key={m}>{m}</li>)}</ul>}
    </div>
  )
}

// ---- one form field of a ticket, user or profile form
const toLocal = (v: string) => v.replace(' ', 'T')
const fromLocal = (v: string) => v.replace('T', ' ')

export function Field({ f, value, onChange, error }: { f: FormField; value: string | boolean | string[]; onChange: (v: string | boolean | string[]) => void; error?: string }) {
  const id = `f${f.id}`
  const err = error || f.error
  let input: ReactNode
  if (f.kind === 'bool')
    input = <label className="checkline"><input type="checkbox" id={id} checked={!!value} onChange={(e) => onChange(e.target.checked)} /> {f.label}</label>
  else if (f.kind === 'memo')
    input = <textarea id={id} className="form-control" rows={5} value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} />
  else if (f.kind === 'date')
    input = <input id={id} className="form-control" type={f.time ? 'datetime-local' : 'date'} value={f.time ? toLocal(String(value ?? '')) : String(value ?? '').slice(0, 10)} onChange={(e) => onChange(f.time ? fromLocal(e.target.value) : e.target.value)} />
  else if (f.kind === 'choice' && f.multi) {
    const sel = Array.isArray(value) ? value : []
    input = (
      <div className="checklist">
        {f.choices.map((c) => (
          <label key={c.key} className="checkline"><input type="checkbox" checked={sel.includes(c.key)} onChange={(e) => onChange(e.target.checked ? [...sel, c.key] : sel.filter((k) => k !== c.key))} /> {c.name}</label>
        ))}
      </div>
    )
  }
  else if (f.kind === 'choice')
    input = (
      <select id={id} className="form-control" value={String(value ?? '')} onChange={(e) => onChange(e.target.value)}>
        <option value="">— {t('Select')} —</option>
        {f.choices.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
      </select>
    )
  else
    input = <input id={id} className="form-control" type={f.name === 'email' ? 'email' : 'text'} value={String(value ?? '')} disabled={f.locked} onChange={(e) => onChange(e.target.value)} />
  return (
    <div className={`form-group${err ? ' has-error' : ''}`}>
      {f.kind !== 'bool' && <label htmlFor={id} className={f.required ? 'required' : ''}>{f.label}</label>}
      {input}
      {f.hint && <small className="hint">{f.hint}</small>}
      {err && <div className="error-text">{err}</div>}
    </div>
  )
}

// the values of a list of fields as the form starts
export const startValues = (fields: FormField[]) => Object.fromEntries(fields.map((f) => [f.id, f.value])) as Record<string, string | boolean | string[]>

// ---- the message: a rich editor when the help desk allows it
export function Message({ rich, html, onChange, label, placeholder }: { rich: boolean; html: string; onChange: (html: string) => void; label: string; placeholder: string }) {
  if (rich) return <RichEditor initial={html} onChange={onChange} placeholder={placeholder} label={label} />
  return <textarea className="form-control" rows={9} aria-label={label} placeholder={placeholder} value={html} onChange={(e) => onChange(e.target.value)} />
}

// ---- files to send along
export function Attach({ files, setFiles, max, types }: { files: File[]; setFiles: (f: File[]) => void; max: number; types: string[] }) {
  const notify = useNotify()
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const add = (list: FileList | null) => {
    if (!list) return
    const ok: File[] = []
    for (const f of Array.from(list)) {
      const ext = '.' + (f.name.split('.').pop() ?? '').toLowerCase()
      if (types.length && !types.includes('.*') && !types.includes(ext)) { notify('err', `${f.name}: ${t('file type is not allowed')}`); continue }
      if (max && f.size > max) { notify('err', `${f.name}: ${t('File is too large')}`); continue }
      ok.push(f)
    }
    setFiles([...files, ...ok])
  }
  const size = fileSize
  return (
    <div className={`filedrop-box${over ? ' over' : ''}`}
      onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); add(e.dataTransfer.files) }}>
      <button type="button" className="btn-secondary" onClick={() => input.current?.click()}><i className="icon-paperclip" /> {t('Choose files or drop them here')}</button>
      <input ref={input} type="file" multiple hidden onChange={(e) => { add(e.target.files); e.target.value = '' }} />
      {files.length > 0 && (
        <ul className="filelist">
          {files.map((f, i) => (
            <li key={`${f.name}${i}`}>{f.name} <small className="muted">{size(f.size)}</small> <button type="button" className="link" aria-label={t('Remove')} onClick={() => setFiles(files.filter((_, j) => j !== i))}>&times;</button></li>
          ))}
        </ul>
      )}
    </div>
  )
}
