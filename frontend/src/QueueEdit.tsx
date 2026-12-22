import { useEffect, useState } from 'react'
import { FormPage, Loading, Tabs, useForm, useLoad } from './Admin'
import { Dialog } from './Actions'
import { adminGet, adminSend } from './api'
import { t } from './i18n'

/* The ticket queue editor: criteria, columns, sorting, row conditions, export fields and a preview. */
type Choice = { id: string; name: string; group?: string }
type In = { w: 'none' | 'multi' | 'select' | 'text' | 'date' | 'datetime' | 'between' | 'between-time' | 'ndays'; choices?: Choice[] }
type Method = { id: string; name: string; in: In }
type FieldDef = { path: string; label: string; methods: Method[] }
type Row = { path: string; method: string; value: unknown; props?: Record<string, string> }
type Col = { id: number; heading: string; width: number; sortable: boolean; name: string }
type Prop = { name: string; choices: Choice[] | null }
type Q = {
  isNew: boolean; id: number; name: string; full: string; parent_id: number; parents: { id: number; name: string }[]; parentCriteria: string
  filter: string; filters: Choice[]; parentFilter: string; sort_id: string; sortOptions: { id: number; name: string }[]; parentSort: string
  fields: FieldDef[]; criteria: Row[]; keywords: string; conditions: Row[]; properties: Prop[]
  columns: { inherit: boolean; rows: Col[]; standard: { heading: string; name: string }[]; available: { id: number; name: string }[] }
  sorting: { inherit: boolean; selected: number[]; available: { id: number; name: string }[] }
  exports: { inherit: boolean; rows: { path: string; heading: string }[]; available: { path: string; name: string }[] }
  csrf: string
}

const move = <T,>(a: T[], i: number, d: number) => { const j = i + d; if (j < 0 || j >= a.length) return a; const b = [...a]; [b[i], b[j]] = [b[j], b[i]]; return b }

function Value({ inp, value, onChange, label }: { inp: In; value: unknown; onChange: (v: unknown) => void; label: string }) {
  const o = (value ?? {}) as Record<string, string>
  switch (inp.w) {
    case 'none': return null
    case 'multi': {
      const cur = (value as string[]) ?? []
      return <span className="chips">{(inp.choices ?? []).map((c) => <label key={c.id} className={'chipbox' + (cur.includes(c.id) ? ' on' : '')}><input type="checkbox" checked={cur.includes(c.id)} onChange={() => onChange(cur.includes(c.id) ? cur.filter((x) => x !== c.id) : [...cur, c.id])} /> {c.name}</label>)}</span>
    }
    case 'select': return <select aria-label={label} value={String(value ?? '')} onChange={(e) => onChange(e.target.value)}><option value="">—</option>{(inp.choices ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
    case 'date': return <input type="date" aria-label={label} value={String(value ?? '').slice(0, 10)} onChange={(e) => onChange(e.target.value)} />
    case 'datetime': return <input type="datetime-local" aria-label={label} value={String(value ?? '').replace(' ', 'T').slice(0, 16)} onChange={(e) => onChange(e.target.value)} />
    case 'between': case 'between-time': {
      const type = inp.w === 'between' ? 'date' : 'datetime-local'
      const v = (s: string) => (inp.w === 'between' ? String(s ?? '').slice(0, 10) : String(s ?? '').replace(' ', 'T').slice(0, 16))
      return <span><input type={type} aria-label={label} value={v(o.left)} onChange={(e) => onChange({ ...o, left: e.target.value })} /> {t('and')} <input type={type} aria-label={label} value={v(o.right)} onChange={(e) => onChange({ ...o, right: e.target.value })} /></span>
    }
    case 'ndays': return <span><input type="number" min={0} style={{ width: '5em' }} aria-label={label} value={o.until ?? ''} onChange={(e) => onChange({ ...o, until: e.target.value, int: o.int ?? 'd' })} /> <select aria-label={label} value={o.int ?? 'd'} onChange={(e) => onChange({ ...o, until: o.until ?? '', int: e.target.value })}>{(inp.choices ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></span>
    default: return <input type="text" aria-label={label} value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} />
  }
}

/* a list of "field, method, value" rows, used for the queue's criteria and for row conditions */
function Rows({ rows, fields, onChange, properties, err }: { rows: Row[]; fields: FieldDef[]; onChange: (r: Row[]) => void; properties?: Prop[]; err?: string }) {
  const by = new Map(fields.map((f) => [f.path, f]))
  const put = (i: number, patch: Partial<Row>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  const first = (f: FieldDef): Row => ({ path: f.path, method: f.methods[0]?.id ?? '', value: null, ...(properties ? { props: {} } : {}) })
  return (
    <div>
      {err && <p className="error">{err}</p>}
      {rows.map((r, i) => {
        const f = by.get(r.path)
        if (!f) return null
        const m = f.methods.find((x) => x.id === r.method) ?? f.methods[0]
        return (
          <div key={i} className="dfield" style={{ borderBottom: '1px solid var(--line, #ddd)', paddingBottom: '.5em' }}>
            <span style={{ display: 'flex', gap: '.5em', flexWrap: 'wrap', alignItems: 'center' }}>
              <strong>{f.label}</strong>
              <select aria-label={t('Method')} value={m?.id} onChange={(e) => put(i, { method: e.target.value, value: null })}>{f.methods.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>
              {m && <Value inp={m.in} value={r.value} onChange={(v) => put(i, { value: v })} label={f.label} />}
              <button type="button" className="btn danger" aria-label={t('Delete')} onClick={() => onChange(rows.filter((_, j) => j !== i))}>{t('Delete')}</button>
            </span>
            {properties && (
              <span style={{ display: 'flex', gap: '.5em', flexWrap: 'wrap', marginTop: '.4em' }}>
                {properties.map((p) => (
                  <label key={p.name}>{p.name}{' '}
                    {p.choices ? <select value={r.props?.[p.name] ?? ''} onChange={(e) => put(i, { props: { ...r.props, [p.name]: e.target.value } })}><option value="">—</option>{p.choices.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
                      : <input type="color" value={r.props?.[p.name] || '#000000'} onChange={(e) => put(i, { props: { ...r.props, [p.name]: e.target.value } })} />}
                  </label>))}
              </span>)}
          </div>)
      })}
      <select aria-label={t('Add Other Field')} value="" onChange={(e) => { const f = by.get(e.target.value); if (f) onChange([...rows, first(f)]) }}>
        <option value="">— {properties ? t('Add a condition') : t('Add Other Field')} —</option>
        {fields.map((f) => <option key={f.path} value={f.path}>{f.label}</option>)}
      </select>
    </div>
  )
}

function ColumnConfig({ id, csrf, onClose, onSaved }: { id: number; csrf: string; onClose: () => void; onSaved: (id: number, name: string) => void }) {
  const { data, error } = useLoad(() => adminGet<{ fields: { k: string; label: string; type: string; options?: Choice[]; none?: string }[]; values: Record<string, string>; csrf: string }>('managequeuecolumn', { id }), [id])
  const [v, setV] = useState<Record<string, string> | null>(null)
  const [err, setErr] = useState('')
  const [fe, setFe] = useState<Record<string, string>>({})
  useEffect(() => { if (data) setV(data.values) }, [data])
  async function save() {
    setErr(''); setFe({})
    try { const r = await adminSend<{ id: number; name: string }>('managequeuesavecolumn', csrf, { ...v, id }); onSaved(r.id, r.name); onClose() } catch (e) {
      setErr(e instanceof Error ? e.message : t('Something went wrong'))
      const errors = (e as { errors?: Record<string, string | string[]> }).errors ?? {}
      setFe(Object.fromEntries(Object.entries(errors).map(([k, x]) => [k, ([] as string[]).concat(x)[0] ?? ''])))
    }
  }
  return (
    <Dialog title={id ? t('Column Config') : t('Add a column')} onClose={onClose}>
      {!data || !v ? <Loading error={error} /> : (
        <div className="kbform">
          {err && <p className="error">{err}</p>}
          {data.fields.map((f) => f.type === 'select' ? (
            <label key={f.k} className="dfield"><span>{f.label}</span>
              <select value={v[f.k] ?? ''} onChange={(e) => setV({ ...v, [f.k]: e.target.value })}>{f.none !== undefined || !(f.options ?? []).some((o) => o.id === '') ? <option value="">—</option> : null}{(f.options ?? []).filter((o) => o.id !== '').map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>
              {fe[f.k] && <small className="error">{fe[f.k]}</small>}</label>
          ) : (
            <label key={f.k} className="dfield"><span>{f.label}</span><input type="text" value={v[f.k] ?? ''} onChange={(e) => setV({ ...v, [f.k]: e.target.value })} />{fe[f.k] && <small className="error">{fe[f.k]}</small>}</label>
          ))}
          <div className="dfoot"><button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button><button type="button" className="send" onClick={save}>{t('Save Changes')}</button></div>
        </div>)}
    </Dialog>
  )
}

function SortConfig({ id, csrf, onClose, onSaved }: { id: number; csrf: string; onClose: () => void; onSaved: (id: number, name: string) => void }) {
  const { data, error } = useLoad(() => adminGet<{ name: string; rows: { path: string; desc: boolean }[]; fields: Choice[]; index: string }>('managequeuesort', { id }), [id])
  const [d, setD] = useState<{ name: string; rows: { path: string; desc: boolean }[]; index: string } | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => { if (data) setD({ name: data.name, rows: data.rows, index: data.index }) }, [data])
  async function save() {
    setErr('')
    try { const r = await adminSend<{ id: number; name: string }>('managequeuesavesort', csrf, { ...d, id }); onSaved(r.id, r.name); onClose() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  return (
    <Dialog title={t('Manage Queue Sorting')} onClose={onClose}>
      {!data || !d ? <Loading error={error} /> : (
        <div className="kbform">
          <p className="muted">{t('Add, and remove the fields in this list using the options below. Sorting can be performed on any field, whether displayed in the queue or not.')}</p>
          {err && <p className="error">{err}</p>}
          <label className="dfield"><span>{t('Name')}</span><input type="text" value={d.name} placeholder={t('Sort Criteria Title')} onChange={(e) => setD({ ...d, name: e.target.value })} /></label>
          {d.rows.map((r, i) => (
            <div key={i} className="dfield" style={{ display: 'flex', gap: '.5em', alignItems: 'center' }}>
              <span>{data.fields.find((f) => f.id === r.path)?.name ?? r.path}</span>
              <label className="check"><input type="checkbox" checked={r.desc} onChange={(e) => setD({ ...d, rows: d.rows.map((x, j) => (j === i ? { ...x, desc: e.target.checked } : x)) })} /> {t('Descending')}</label>
              <button type="button" className="btn" aria-label={t('Move up')} onClick={() => setD({ ...d, rows: move(d.rows, i, -1) })}>↑</button>
              <button type="button" className="btn" aria-label={t('Move down')} onClick={() => setD({ ...d, rows: move(d.rows, i, 1) })}>↓</button>
              <button type="button" className="btn danger" onClick={() => setD({ ...d, rows: d.rows.filter((_, j) => j !== i) })}>{t('Delete')}</button>
            </div>))}
          <select aria-label={t('Add a column')} value="" onChange={(e) => e.target.value && setD({ ...d, rows: [...d.rows, { path: e.target.value, desc: false }] })}><option value="">— {t('Add a column')} —</option>{data.fields.filter((f) => !d.rows.some((r) => r.path === f.id)).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</select>
          {d.index !== '' && <label className="dfield"><span>{t('Database Index')}</span><input type="text" value={d.index} placeholder={t('Automatic')} onChange={(e) => setD({ ...d, index: e.target.value })} /><small className="muted">{t('Use this index when sorting on this column')}</small></label>}
          <div className="dfoot"><button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button><button type="button" className="send" onClick={save}>{t('Save Changes')}</button></div>
        </div>)}
    </Dialog>
  )
}

export function QueueEditor({ id, parent, clone }: { id?: number; parent?: number; clone?: number }) {
  const { data, error } = useLoad(() => adminGet<Q>('managequeueitem', { id: id ?? 0, parent, clone }), [id, parent, clone])
  const [q, setQ] = useState<Q | null>(null)
  const [tab, setTab] = useState('criteria')
  const [dlg, setDlg] = useState<null | { kind: 'col' | 'sort'; id: number }>(null)
  const [pv, setPv] = useState<{ head: string[]; rows: string[][]; criteria: string } | null>(null)
  const [pvErr, setPvErr] = useState('')
  const back = '#/admin/manage/settickets'
  const f = useForm('managequeuesave', data?.csrf, back)
  useEffect(() => { if (data) setQ(data) }, [data])
  if (!data || !q) return <Loading error={error} />
  const set = (p: Partial<Q>) => setQ({ ...q, ...p })
  const body = () => ({ id: q.id, name: q.name, parent_id: q.parent_id, filter: q.filter, sort_id: q.sort_id, criteria: q.criteria, keywords: q.keywords, conditions: q.conditions,
    columns: q.columns.rows, inherit_columns: q.columns.inherit, sorts: q.sorting.selected, inherit_sorting: q.sorting.inherit, exports: q.exports.rows, inherit_exports: q.exports.inherit })
  async function preview() {
    setPvErr(''); setPv(null)
    try { setPv(await adminSend<{ head: string[]; rows: string[][]; criteria: string }>('managequeuepreview', q!.csrf, body())) } catch (e) { setPvErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  const parentChanged = async (pid: number) => {
    set({ parent_id: pid, parentCriteria: '', parentFilter: '', parentSort: '' })
    if (!pid) return
    try { const d = await adminGet<Q & { describe: string; ownFilter: string; ownSort: string }>('managequeueitem', { id: pid }); setQ((c) => (c && c.parent_id === pid ? { ...c, parentCriteria: d.describe, parentFilter: d.ownFilter, parentSort: d.ownSort } : c)) } catch { /* the parent's details are only a hint */ }
  }
  const tabs: [string, string][] = [['criteria', t('Criteria')], ['columns', t('Columns')], ['sort', t('Sort')], ['conditions', t('Conditions')], ['export', t('Export')], ['preview', t('Preview')]]
  const col = q.columns
  const used = new Set(col.rows.map((c) => c.id))
  return (
    <FormPage title={q.isNew ? t('Add New Queue') : `${t('Manage Custom Queue')} — ${q.full}`} back={back} err={f.err} busy={f.busy} onSave={() => f.save(body())} saveLabel={q.isNew ? t('Create') : t('Save Changes')}>
      <p><a href={back}>{t('Ticket Queues')}</a></p>
      <Tabs tabs={tabs} cur={tab} onPick={(k) => { setTab(k); if (k === 'preview') preview() }} />
      {tab === 'criteria' && (
        <>
          <label className="dfield"><span>{t('Queue Name')}</span><input type="text" value={q.name} onChange={(e) => set({ name: e.target.value })} />{f.fe.name && <small className="error">{f.fe.name}</small>}</label>
          <label className="dfield"><span>{t('Parent Queue')}</span>
            <select value={q.parent_id} onChange={(e) => parentChanged(Number(e.target.value))}><option value={0}>— {t('Top-Level Queue')} —</option>{q.parents.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>{f.fe.parent_id && <small className="error">{f.fe.parent_id}</small>}</label>
          {q.parent_id > 0 && q.parentCriteria && <div className="dfield"><strong>{t('Inherited Criteria')}</strong><pre style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{q.parentCriteria}</pre></div>}
          <div className="dfield"><strong>{t('Queue Search Criteria')}</strong></div>
          <label className="dfield"><span>{t('Keywords — Optional')}</span><input type="text" value={q.keywords} onChange={(e) => set({ keywords: e.target.value })} /></label>
          <Rows rows={q.criteria} fields={q.fields} onChange={(criteria) => set({ criteria })} err={f.fe.criteria} />
          <label className="dfield"><span>{t('Quick Filter')}</span>
            <select value={q.filter} onChange={(e) => set({ filter: e.target.value })}><option value="">— {t('None')} —</option><option value="::">— {t('Inherit from parent')}{q.parentFilter ? ` (${q.parentFilter})` : ''} —</option>{q.filters.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select>{f.fe.filter && <small className="error">{f.fe.filter}</small>}</label>
          <label className="dfield"><span>{t('Default Sorting')}</span>
            <select value={q.sort_id} onChange={(e) => set({ sort_id: e.target.value })}><option value="">— {t('None')} —</option><option value="::">— {t('Inherit from parent')}{q.parentSort ? ` (${q.parentSort})` : ''} —</option>{q.sortOptions.map((x) => <option key={x.id} value={String(x.id)}>{x.name}</option>)}</select>{f.fe.sort_id && <small className="error">{f.fe.sort_id}</small>}</label>
        </>)}
      {tab === 'columns' && (
        <>
          <p className="muted">{t('Add, and remove the fields in this list using the options below. Drag columns to reorder them.')}</p>
          {q.parent_id > 0 && <label className="check"><input type="checkbox" checked={col.inherit} onChange={(e) => set({ columns: { ...col, inherit: e.target.checked } })} /> {t('Inherit columns from the parent queue')}</label>}
          {col.inherit ? (
            <table className="utable"><tbody>{col.standard.map((c, i) => <tr key={i}><td>{c.heading}</td><td>{c.name}</td></tr>)}</tbody></table>
          ) : (
            <>
              <table className="utable"><thead><tr><th>{t('Heading and Width')}</th><th>{t('Column Details')}</th><th>{t('Sortable')}</th><th /></tr></thead><tbody>
                {col.rows.map((c, i) => {
                  const put = (patch: Partial<Col>) => set({ columns: { ...col, rows: col.rows.map((x, j) => (j === i ? { ...x, ...patch } : x)) } })
                  return (
                    <tr key={c.id}>
                      <td><input type="text" aria-label={t('Heading')} value={c.heading} onChange={(e) => put({ heading: e.target.value })} /> <input type="number" aria-label={t('Width')} style={{ width: '5em' }} value={c.width} onChange={(e) => put({ width: Number(e.target.value) })} /></td>
                      <td>{c.name} <button type="button" className="btn" onClick={() => setDlg({ kind: 'col', id: c.id })}>{t('Config')}</button></td>
                      <td><input type="checkbox" aria-label={t('Sortable')} checked={c.sortable} onChange={(e) => put({ sortable: e.target.checked })} /></td>
                      <td><button type="button" className="btn" aria-label={t('Move up')} onClick={() => set({ columns: { ...col, rows: move(col.rows, i, -1) } })}>↑</button> <button type="button" className="btn" aria-label={t('Move down')} onClick={() => set({ columns: { ...col, rows: move(col.rows, i, 1) } })}>↓</button> <button type="button" className="btn danger" onClick={() => set({ columns: { ...col, rows: col.rows.filter((_, j) => j !== i) } })}>{t('Delete')}</button></td>
                    </tr>)
                })}
                {!col.rows.length && <tr><td colSpan={4} className="muted">{t('Nothing here yet')}</td></tr>}
              </tbody></table>
              <select aria-label={t('Add a column')} value="" onChange={(e) => { const a = col.available.find((x) => x.id === Number(e.target.value)); if (a) set({ columns: { ...col, rows: [...col.rows, { id: a.id, heading: a.name, width: 100, sortable: true, name: a.name }] } }) }}>
                <option value="">— {t('Add a column')} —</option>{col.available.filter((a) => !used.has(a.id)).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>{' '}
              <button type="button" className="btn" onClick={() => setDlg({ kind: 'col', id: 0 })}>{t('Add New')}</button>
            </>)}
        </>)}
      {tab === 'sort' && (
        <>
          <p className="muted">{t('Select the sorting options available in the sorting drop-down when viewing the queue. New items can be added via the drop-down below.')}</p>
          {q.parent_id > 0 && <label className="check"><input type="checkbox" checked={q.sorting.inherit} onChange={(e) => set({ sorting: { ...q.sorting, inherit: e.target.checked } })} /> {t('Inherit sorting from the parent queue')}</label>}
          {!q.sorting.inherit && (
            <>
              <table className="utable"><thead><tr><th>{t('Name')}</th><th>{t('Details')}</th><th /></tr></thead><tbody>
                {q.sorting.selected.map((sid, i) => (
                  <tr key={sid}><td>{q.sorting.available.find((a) => a.id === sid)?.name ?? sid}</td><td><button type="button" className="btn" onClick={() => setDlg({ kind: 'sort', id: sid })}>{t('Config')}</button></td>
                    <td><button type="button" className="btn" aria-label={t('Move up')} onClick={() => set({ sorting: { ...q.sorting, selected: move(q.sorting.selected, i, -1) } })}>↑</button> <button type="button" className="btn" aria-label={t('Move down')} onClick={() => set({ sorting: { ...q.sorting, selected: move(q.sorting.selected, i, 1) } })}>↓</button> <button type="button" className="btn danger" onClick={() => set({ sorting: { ...q.sorting, selected: q.sorting.selected.filter((x) => x !== sid) } })}>{t('Delete')}</button></td></tr>))}
                {!q.sorting.selected.length && <tr><td colSpan={3} className="muted">{t('Nothing here yet')}</td></tr>}
              </tbody></table>
              <select aria-label={t('Add Sort Criteria')} value="" onChange={(e) => e.target.value && set({ sorting: { ...q.sorting, selected: [...q.sorting.selected, Number(e.target.value)] } })}>
                <option value="">— {t('Add Sort Criteria')} —</option>{q.sorting.available.filter((a) => !q.sorting.selected.includes(a.id)).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>{' '}
              <button type="button" className="btn" onClick={() => setDlg({ kind: 'sort', id: 0 })}>{t('Add New Sort Criteria')}</button>
            </>)}
        </>)}
      {tab === 'conditions' && (
        <>
          <p className="muted">{t('Conditions are used to change the view of the data in a row based on some conditions of the data. For instance, a column might be shown bold if some condition is met.')} {t('These conditions apply to an entire row in the queue.')}</p>
          <Rows rows={q.conditions} fields={q.fields} properties={q.properties} onChange={(conditions) => set({ conditions })} err={f.fe.conditions} />
        </>)}
      {tab === 'export' && (
        <>
          <p className="muted">{t('Add, and remove the fields in this list using the options below. Drag fields to reorder them.')}</p>
          {q.parent_id > 0 && <label className="check"><input type="checkbox" checked={q.exports.inherit} onChange={(e) => set({ exports: { ...q.exports, inherit: e.target.checked } })} /> {t('Inherit export fields from the parent queue')}</label>}
          {!q.exports.inherit && (
            <>
              <table className="utable"><thead><tr><th>{t('Heading')}</th><th /></tr></thead><tbody>
                {q.exports.rows.map((r, i) => (
                  <tr key={r.path}><td><input type="text" aria-label={t('Heading')} value={r.heading} onChange={(e) => set({ exports: { ...q.exports, rows: q.exports.rows.map((x, j) => (j === i ? { ...x, heading: e.target.value } : x)) } })} /></td>
                    <td><button type="button" className="btn" aria-label={t('Move up')} onClick={() => set({ exports: { ...q.exports, rows: move(q.exports.rows, i, -1) } })}>↑</button> <button type="button" className="btn" aria-label={t('Move down')} onClick={() => set({ exports: { ...q.exports, rows: move(q.exports.rows, i, 1) } })}>↓</button> <button type="button" className="btn danger" onClick={() => set({ exports: { ...q.exports, rows: q.exports.rows.filter((_, j) => j !== i) } })}>{t('Delete')}</button></td></tr>))}
                {!q.exports.rows.length && <tr><td colSpan={2} className="muted">{t('The standard export fields are used')}</td></tr>}
              </tbody></table>
              <select aria-label={t('Add a field')} value="" onChange={(e) => { const a = q.exports.available.find((x) => x.path === e.target.value); if (a) set({ exports: { ...q.exports, rows: [...q.exports.rows, { path: a.path, heading: a.name }] } }) }}>
                <option value="">— {t('Add a field')} —</option>{q.exports.available.filter((a) => !q.exports.rows.some((r) => r.path === a.path)).map((a) => <option key={a.path} value={a.path}>{a.name}</option>)}
              </select>
            </>)}
        </>)}
      {tab === 'preview' && (
        <>
          {pvErr && <p className="error">{pvErr}</p>}
          {!pv && !pvErr && <p className="muted">{t('Working…')}</p>}
          {pv && (
            <>
              {pv.criteria && <pre style={{ whiteSpace: 'pre-wrap' }}>{pv.criteria}</pre>}
              <table className="utable"><thead><tr>{pv.head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead><tbody>
                {pv.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}
                {!pv.rows.length && <tr><td colSpan={Math.max(1, pv.head.length)} className="muted">{t('Nothing here yet')}</td></tr>}
              </tbody></table>
            </>)}
        </>)}
      {dlg?.kind === 'col' && <ColumnConfig id={dlg.id} csrf={q.csrf} onClose={() => setDlg(null)} onSaved={(cid, name) => setQ((c) => c && ({ ...c, columns: { ...c.columns, available: c.columns.available.some((a) => a.id === cid) ? c.columns.available.map((a) => (a.id === cid ? { ...a, name } : a)) : [...c.columns.available, { id: cid, name }], rows: c.columns.rows.map((r) => (r.id === cid ? { ...r, name } : r)) } }))} />}
      {dlg?.kind === 'sort' && <SortConfig id={dlg.id} csrf={q.csrf} onClose={() => setDlg(null)} onSaved={(sid, name) => setQ((c) => c && ({ ...c, sorting: { ...c.sorting, available: c.sorting.available.some((a) => a.id === sid) ? c.sorting.available.map((a) => (a.id === sid ? { ...a, name } : a)) : [...c.sorting.available, { id: sid, name }], selected: c.sorting.selected.includes(sid) ? c.sorting.selected : [...c.sorting.selected, sid] }, sortOptions: c.sortOptions.some((a) => a.id === sid) ? c.sortOptions : c.sortOptions }))} />}
    </FormPage>
  )
}
