import { useEffect, useState } from 'react'
import { Dialog } from './Actions'
import { fetchForms, saveForms, type RecordKind, type RecordFormsData } from './api'
import { t } from './i18n'

// add, remove and order the forms of a ticket, user or organization
export function FormsDialog({ kind, id, onClose, onSaved }: { kind: RecordKind; id: number; onClose: () => void; onSaved: () => void }) {
  const [data, setData] = useState<RecordFormsData | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const fail = (e: unknown) => setError(e instanceof Error ? e.message : t('Something went wrong'))
  useEffect(() => { fetchForms(kind, id).then(setData).catch(fail) }, [kind, id])

  const titles = data ? [...data.forms, ...data.available] : []
  function add(form: number) {
    const found = data!.available.find((f) => f.id === form)!
    setData({ forms: [...data!.forms, { ...found, removable: true }], available: data!.available.filter((f) => f.id !== form) })
  }
  function remove(form: number) {
    const found = titles.find((f) => f.id === form)!
    setData({ forms: data!.forms.filter((f) => f.id !== form), available: [...data!.available, { id: found.id, title: found.title }] })
  }
  function up(i: number) {
    const forms = [...data!.forms]
    forms.splice(i - 1, 0, ...forms.splice(i, 1))
    setData({ ...data!, forms })
  }
  async function save() {
    setBusy(true); setError('')
    try { await saveForms(kind, id, data!.forms.map((f) => f.id)); onSaved(); onClose() } catch (e) { fail(e); setBusy(false) }
  }

  return (
    <Dialog title={t('Manage Forms')} onClose={onClose}>
      {data && (
        <>
          <ul className="formlist">
            {data.forms.map((f, i) => (
              <li key={f.id} className="row">
                <span>{f.title}</span>
                <span className="spacer" />
                {i > 0 && <button type="button" className="link" onClick={() => up(i)}>{t('Move up')}</button>}
                {f.removable && <button type="button" className="link" onClick={() => remove(f.id)}>{t('Remove')}</button>}
              </li>
            ))}
          </ul>
          {data.available.length > 0 && (
            <label className="dfield"><span>{t('Add a form')}</span>
              <select value="" onChange={(e) => e.target.value && add(Number(e.target.value))}>
                <option value="">—</option>
                {data.available.map((f) => <option key={f.id} value={f.id}>{f.title}</option>)}
              </select>
            </label>
          )}
          <p className="hint">{t('Removing a form deletes the values entered in it.')}</p>
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !data} onClick={save}>{busy ? t('Working…') : t('Save')}</button>
      </div>
    </Dialog>
  )
}
