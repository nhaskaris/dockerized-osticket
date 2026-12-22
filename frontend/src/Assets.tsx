import { useEffect, useRef, useState } from 'react'
import { Dialog } from './Actions'
import { adminGet, adminSend, AuthError } from './api'
import { django as djangoCall, hasSession } from './django'
import { Loading, Notice, useLoad } from './Admin'
import { t } from './i18n'

/* The Asset Manager: images kept in /images/, to be used by their full URL (e-mail templates, pages, signatures). */
type Asset = { name: string; image: boolean; url: string; size: number }
const msg = (e: unknown) => (e instanceof Error ? e.message : t('Something went wrong'))
const fail = (e: unknown, set: (m: string) => void) => { if (e instanceof AuthError) location.href = '/scp/login.php'; else set(msg(e)) }
const kb = (n: number) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB')

export function Assets() {
  const { data, error, reload } = useLoad<{ rows: Asset[]; csrf: string }>(() => adminGet('adminassets'), [])
  const [err, setErr] = useState('')
  const [note, setNote] = useState('')
  const [warn, setWarn] = useState('')
  const [busy, setBusy] = useState(false)
  const [over, setOver] = useState(false)
  const [del, setDel] = useState<Asset | null>(null)
  const [copied, setCopied] = useState('')
  const csrf = useRef('')
  csrf.current = data?.csrf ?? csrf.current

  async function upload(files: File[]) {
    if (!files.length || !csrf.current) return
    setBusy(true); setErr(''); setNote(''); setWarn('')
    try {
      const form = new FormData()
      const django = await hasSession()
      files.forEach((f) => form.append(django ? 'files' : 'files[]', f))
      if (django) {
        const d = await djangoCall<{ failed: { name: string; detail: string }[] }>('POST', '/assets', form)
        setNote(t('Successfully updated')); setWarn(d?.failed.map((x) => `${x.name}: ${x.detail}`).join(' ') ?? ''); reload()
      } else {
        const res = await fetch('/scp/app-api.php?r=adminassetupload', { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', 'X-CSRFToken': csrf.current }, body: form })
        if (res.status === 401) throw new AuthError('Session expired')
        const b = (await res.json().catch(() => null)) as { message?: string; warn?: string } | null
        if (!res.ok) throw new Error(b?.message || t('Request failed (%s)', res.status))
        setNote(b?.message ?? ''); setWarn(b?.warn ?? ''); reload()
      }
    } catch (e) { fail(e, setErr) }
    setBusy(false)
  }
  // pasting an image (a screenshot) uploads it as well
  useEffect(() => {
    const paste = (e: ClipboardEvent) => { const f = [...(e.clipboardData?.files ?? [])].filter((x) => x.type.startsWith('image/')); if (f.length) { e.preventDefault(); upload(f) } }
    document.addEventListener('paste', paste)
    return () => document.removeEventListener('paste', paste)
  })

  async function remove() {
    if (!del) return
    try { const r = await adminSend<{ message?: string }>('adminassetdelete', csrf.current, { name: del.name }); setNote(r.message ?? ''); setDel(null); reload() } catch (e) { fail(e, setErr); setDel(null) }
  }
  async function copy(a: Asset) {
    try { await navigator.clipboard.writeText(a.url); setCopied(a.name); setTimeout(() => setCopied(''), 1200) } catch { setErr(t('Unable to copy')) }
  }

  if (!data) return <Loading error={error} />
  return (
    <div className="users admin">
      <div className="usershead"><h1>{t('Asset Manager')}<span className="count">{data.rows.length}</span></h1></div>
      <Notice err={err} note={note} warn={warn} />
      <p className="muted">{t('Upload images to use them by their full URL, for example in e-mail templates and pages. You can also paste an image from the clipboard on this page.')}</p>
      <div className={'dropzone' + (over ? ' over' : '')} style={{ border: '2px dashed var(--line, #cbd5e0)', borderRadius: 8, padding: '1.5rem', textAlign: 'center', margin: '1rem 0', background: over ? 'rgba(66,153,225,.08)' : undefined }}
        onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); upload([...e.dataTransfer.files]) }}>
        <label className="btn">{busy ? t('Working…') : t('Choose images')}<input type="file" multiple accept="image/jpeg,image/png,image/gif,image/webp" hidden disabled={busy} onChange={(e) => { upload([...(e.target.files ?? [])]); e.target.value = '' }} /></label>
        <p className="muted">{t('or drop them here')} — {t('JPG, PNG, GIF or WebP, up to 5 MB')}</p>
      </div>
      <table className="utable">
        <thead><tr><th>{t('Preview')}</th><th>{t('File Name')}</th><th>{t('Size')}</th><th /></tr></thead>
        <tbody>
          {data.rows.map((a) => (
            <tr key={a.name}>
              <td>{a.image ? <img src={a.url} alt="" style={{ maxWidth: 80, maxHeight: 48, objectFit: 'contain' }} /> : '—'}</td>
              <td><a href={a.url} target="_blank" rel="noreferrer">{a.name}</a></td>
              <td>{kb(a.size)}</td>
              <td style={{ textAlign: 'right' }}>
                <button type="button" className="btn" onClick={() => copy(a)}>{copied === a.name ? t('Copied!') : t('Copy URL')}</button>{' '}
                {a.image && <button type="button" className="btn danger" onClick={() => setDel(a)}>{t('Delete')}</button>}
              </td>
            </tr>))}
          {!data.rows.length && <tr><td colSpan={4} className="muted">{t('Nothing here yet')}</td></tr>}
        </tbody>
      </table>
      {del && (
        <Dialog title={t('Delete Permanently?')} onClose={() => setDel(null)}>
          <p>{t('This removes %s for good. Anything that still uses its URL will show a broken image.', del.name)}</p>
          <div className="dfoot"><button type="button" className="btn" onClick={() => setDel(null)}>{t('Cancel')}</button><button type="button" className="btn danger" onClick={remove}>{t('Delete File')}</button></div>
        </Dialog>)}
    </div>
  )
}
