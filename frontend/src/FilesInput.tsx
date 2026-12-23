import { useState } from 'react'
import type { FieldInfo } from './api'
import { t } from './i18n'
import { upload } from './tickets'

// an upload field: the value is the ids of the files it keeps and the tokens of new uploads
export function FilesInput({ f, onChange }: { f: FieldInfo; onChange: (v: string[]) => void }) {
  const [list, setList] = useState(() => (f.held ?? []).map((x) => ({ key: String(x.id), name: x.name })))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const set = (next: typeof list) => { setList(next); onChange(next.map((x) => x.key)) }
  async function add(files: File[]) {
    setBusy(true); setError('')
    try {
      const tokens = await upload(files)
      set([...list, ...tokens.map((key, i) => ({ key, name: files[i].name }))])
    } catch (e) { setError(e instanceof Error ? e.message : t('Something went wrong')) }
    setBusy(false)
  }
  return (
    <span className="filesinput">
      {list.map((x) => (
        <span key={x.key} className="row">
          <span>📎 {x.name}</span>
          <button type="button" className="link" onClick={() => set(list.filter((y) => y.key !== x.key))}>{t('Remove')}</button>
        </span>
      ))}
      <input type="file" multiple disabled={busy} aria-label={f.label} onChange={(e) => { add([...(e.target.files ?? [])]); e.target.value = '' }} />
      {error && <span className="error" role="alert">{error}</span>}
    </span>
  )
}

export function FileLinks({ f }: { f: FieldInfo }) {
  return <>{f.held?.map((x) => <a key={x.id} className="filelink" href={x.url} target="_blank" rel="noopener">📎 {x.name}</a>)}</>
}
