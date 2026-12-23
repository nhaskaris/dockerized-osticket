import { FormBlocks, type FRow, type NRow } from './FormBuilder'
import { Fragment, useEffect, useState } from 'react'
import { AdminList, Fe, FormPage, Loading, Tabs, useForm, useLoad, useNote, Notice } from './Admin'
import { adminGet, adminSend, adminSendForm } from './api'
import { Dialog } from './Actions'
import { KeyReveal, RotateKey } from './ApiKeys'
import RichEditor from './RichEditor'
import Translations from './Translations'
import { t } from './i18n'
import { SkPage } from './Skeleton'

/* The Manage menu: one list and one form that are drawn from what the server describes
   (columns, actions, fields), so a help topic, an SLA plan, an API key or a page differ only on the server. */
type Cond = [string, unknown, boolean?]
type Opt = { id: number | string; name: string; group?: string }
type Field = { group?: string; wide?: boolean; disabled?: boolean; k: string; label: string; type: 'text' | 'number' | 'textarea' | 'check' | 'select' | 'readonly' | 'rich' | 'password' | 'multi' | 'info' | 'date' | 'time' | 'auth' | 'color'; account?: string; tab?: string; options?: Opt[]; none?: string; num?: boolean; zero?: string; text?: string; help?: string; readonly?: boolean; when?: Cond | Cond[] }
type Item = { note?: string; isNew: boolean; title: string; fields: Field[]; values: Record<string, unknown>; tabs?: [string, string][]; extra?: { forms: { id: number; title: string; type?: string; fields: { id: number; label: string; type: string; visibility: string; name: string }[] }[] }; csrf: string }
type Row = { id: number; locked?: boolean }

export function ManageList({ res }: { res: string }) {
  const note = useNote()
  return (
    <AdminList<Row> fromServer title="" route="managelist" mass={`managemass&res=${res}`} params={{ res }} cols={[]} acts={[]} newHref={`#/admin/manage/${res}/new`} newLabel="" rowHref={(r) => `#/admin/manage/${res}/${r.id}`} empty={t('Nothing here yet')}>
      {(d, reload, say) => <>{note && <Notice note={note} />}{res === 'plugin' && <Available list={(d as unknown as { available: Avail[] | null }).available ?? []} csrf={d.csrf} reload={reload} say={say} />}</>}
    </AdminList>
  )
}

const html = (s: string) => s.replace(/<[^>]+>/g, (m) => (/^<\/?(strong|em|b|i)>$/i.test(m) ? m : ''))
const Label = ({ s }: { s: string }) => <span dangerouslySetInnerHTML={{ __html: html(s) }} />

export type Sub = { kind: 'instance' | 'entry' | 'field' | 'item' | 'tpl'; n: number; code?: string }
const SUB = { instance: { get: 'manageplugininstance', save: 'managepluginsaveinstance' }, entry: { get: 'managescheduleentry', save: 'managesaveentry' }, field: { get: 'managefieldconfig', save: 'managesavefieldconfig' }, item: { get: 'managelistitem', save: 'managesavelistitem' }, tpl: { get: 'managetemplate', save: 'managesavetemplate' } }

const TRANSLATED: Record<string, string> = { topic: 'help-topic', form: 'form', list: 'list', page: 'page', sla: 'sla' }

export function ManageForm({ res, id, sub, clone }: { res: string; id?: number; sub?: Sub; clone?: number }) {
  const back = sub ? `#/admin/manage/${res}/${id}` : `#/admin/manage/${res}`
  const { data, error } = useLoad<Item>(() => (sub ? adminGet<Item>(SUB[sub.kind].get, { res, id, xid: sub.n || undefined, code: sub.code }) : adminGet<Item>('manageitem', { res, id, clone })), [res, id, sub?.kind, sub?.n, sub?.code, clone])
  const [v, setV] = useState<Record<string, unknown> | null>(null)
  const [tab, setTab] = useState('')
  const [sent, setSent] = useState('')
  const [secret, setSecret] = useState('')
  const single = res === 'emailtest' || res.startsWith('set')
  const f = useForm(sub ? SUB[sub.kind].save : `managesave&res=${res}`, data?.csrf, back)
  useEffect(() => { if (data) { setV(data.values); setTab(data.tabs?.[0]?.[0] ?? '') } }, [data])
  if (!data || !v) return <Loading error={error} />
  const d = data
  if (secret) return <KeyReveal secret={secret} onDone={() => { location.hash = back }} />
  const set = (k: string, x: unknown) => setV((c) => (c ? { ...c, [k]: x } : c))
  const holds = ([k, x, not]: Cond) => (Array.isArray(x) ? x.includes(v[k]) : v[k] === x) !== !!not
  const shown = (fl: Field) => (!fl.when || (Array.isArray(fl.when[0]) ? (fl.when as Cond[]).every(holds) : holds(fl.when as Cond))) && (!d.tabs || !fl.tab || fl.tab === tab)
  const title = d.isNew || single ? d.title : String(v.name ?? v.title ?? v.topic ?? v.key ?? v.apikey ?? v.ipaddr ?? d.title)
  return (
    <FormPage title={title} back={back} err={f.err} busy={f.busy} onSave={() => f.save(sub ? { ...v, res, id, xid: sub.n, code: sub.code } : { ...v, id }, single ? (r) => { setSent(r.message ?? ''); window.scrollTo(0, 0) } : res === 'apikey' && d.isNew ? (r) => { const k = (r as { secret?: string }).secret; if (k) setSecret(k); else location.hash = back } : undefined)} saveLabel={res === 'emailtest' ? t('Send Message') : d.isNew ? t('Create') : t('Save Changes')}>
      {sent && <Notice note={sent} />}
      {d.note && <p className="muted">{d.note}</p>}
      {d.tabs && <Tabs cur={tab} onPick={setTab} tabs={d.tabs} />}
      {d.fields.filter(shown).map((fl, i, all) => <Fragment key={fl.k}>{fl.group && fl.group !== all[i - 1]?.group && <h3 className="fgroup">{fl.group}</h3>}<FieldView fl={fl} v={v} set={set} fe={f.fe} isNew={d.isNew} ctx={{ id, csrf: d.csrf }} /></Fragment>)}
      {d.tabs && tab === 'forms' && d.extra?.forms && <TopicForms extra={d.extra as NonNullable<Item['extra']>} v={v} set={set} />}
      {res === 'apikey' && !sub && !d.isNew && id && <RotateKey id={id} csrf={d.csrf} />}
      {TRANSLATED[res] && !sub && !d.isNew && id && (!d.tabs || tab === d.tabs[0][0]) && <Translations kind={TRANSLATED[res]} id={id} />}
      {res === 'plugin' && !sub && !d.isNew && d.extra && <Instances pid={id!} extra={d.extra as unknown as { instances: { id: number; name: string; enabled: boolean }[]; warn: string }} csrf={d.csrf} />}
      {(res === 'form' || res === 'list') && !sub && d.extra && (d.extra as unknown as EditorExtra).editor && <FieldsEditor res={res} id={id} extra={d.extra as unknown as EditorExtra} v={v} set={set} fe={f.fe} />}
      {(res === 'form' || res === 'list') && !sub && d.extra && (d.extra as unknown as EditorExtra).notes && <div className="dfield"><span>{t('Internal Notes')}</span><RichEditor initial={String(v.notes ?? '')} onChange={(h) => set('notes', h)} placeholder={t('Internal Notes')} label={t('Internal Notes')} /></div>}
      {res === 'list' && !sub && !d.isNew && d.extra && (d.extra as unknown as EditorExtra).items && <ListItems lid={id!} extra={d.extra as unknown as EditorExtra} csrf={d.csrf} />}
      {res === 'filter' && !sub && tab === 'rules' && d.extra && <FilterRules extra={d.extra as unknown as FilterExtra} v={v} set={set} fe={f.fe} />}
      {res === 'filter' && !sub && tab === 'actions' && d.extra && <FilterActions extra={d.extra as unknown as FilterExtra} v={v} set={set} />}
      {res.startsWith('set') && !sub && tab === 'templates' && d.extra && <SettingsPages pages={(d.extra as unknown as { pages: { id: number; title: string; notes: string; updated: string }[] }).pages ?? []} />}
      {res === 'settasks' && !sub && tab === 'settings' && (d.extra as unknown as { fieldConfig?: { form: number; field: number } } | undefined)?.fieldConfig && <div className="dfield"><span>{t('Task Attachment Settings')}</span><a className="btn" href={`#/admin/manage/form/${(d.extra as unknown as { fieldConfig: { form: number } }).fieldConfig.form}/field/${(d.extra as unknown as { fieldConfig: { field: number } }).fieldConfig.field}`}>{t('Config')}</a></div>}
      {res === 'setpages' && !sub && (tab === 'logos' || tab === 'backdrops') && d.extra && <Logos kind={tab === 'logos' ? 'logo' : 'backdrop'} first={(d.extra as unknown as { logos: LogoSet }).logos} v={v} set={set} csrf={d.csrf} />}
      {res === 'settickets' && !sub && tab === 'queues' && d.extra && <QueueList rows={(d.extra as unknown as { queues: QRow[] }).queues} v={v} set={set} csrf={d.csrf} />}
      {res === 'settickets' && !sub && tab === 'settings' && (d.extra as unknown as { fieldConfig?: { form: number; field: number } } | undefined)?.fieldConfig && <div className="dfield"><span>{t('Ticket Attachment Settings')}</span><a className="btn" href={`#/admin/manage/form/${(d.extra as unknown as { fieldConfig: { form: number } }).fieldConfig.form}/field/${(d.extra as unknown as { fieldConfig: { field: number } }).fieldConfig.field}`}>{t('Config')}</a></div>}
      {res === 'tplset' && !sub && !d.isNew && d.extra && <TemplateList sid={id!} extra={d.extra as unknown as { templates: { group: string; code: string; name: string; desc: string; updated: string }[] }} />}
      {res === 'schedule' && !sub && !d.isNew && d.extra && <ScheduleExtras sid={id!} extra={d.extra as unknown as SchedExtra} v={v} set={set} csrf={d.csrf} />}
    </FormPage>
  )
}

function FieldView({ fl, v, set, fe, isNew, ctx }: { fl: Field; v: Record<string, unknown>; set: (k: string, x: unknown) => void; fe: Record<string, string>; isNew: boolean; ctx?: { id?: number; csrf: string } }) {
        const val = v[fl.k]
        const err = <Fe e={fe[fl.k]} />
        if (fl.type === 'check') return <div key={fl.k} className="dfield">{fl.label && <span>{fl.label}</span>}<label className="check"><input type="checkbox" disabled={fl.disabled} checked={!!val} onChange={(e) => set(fl.k, e.target.checked)} /> <Label s={fl.text ?? fl.label} /></label>{fl.help && <small className="muted">{fl.help}</small>}{err}</div>
        if (fl.type === 'auth') return <AuthField key={fl.k} fl={fl} v={v} set={set} fe={fe} ctx={ctx} />
        if (fl.type === 'info') return <div key={fl.k} className="dfield"><strong>{fl.label}</strong>{fl.text && <small className="muted">{fl.text}</small>}</div>
        if (fl.type === 'multi') return <fieldset key={fl.k} className="dfield"><legend>{fl.label}</legend>{(fl.options ?? []).map((o) => { const cur = (val as string[]) ?? []; const key = String(o.id); return <label className="check" key={key}><input type="checkbox" checked={cur.includes(key)} onChange={(e) => set(fl.k, e.target.checked ? [...cur, key] : cur.filter((x) => x !== key))} /> {o.name}</label> })}{err}</fieldset>
        if (fl.type === 'password') return <label key={fl.k} className="dfield"><span>{fl.label}</span><input type="password" autoComplete="new-password" value={String(val ?? '')} placeholder={v['_keep_' + fl.k] ? t('Unchanged') : ''} onChange={(e) => set(fl.k, e.target.value)} />{fl.help && <small className="muted">{fl.help}</small>}{err}</label>
        if (fl.type === 'rich') return <div key={fl.k} className="dfield"><span>{fl.label}</span><RichEditor initial={String(val ?? '')} onChange={(h) => set(fl.k, h)} placeholder={fl.label} label={fl.label} />{err}</div>
        if (fl.type === 'textarea') return <label key={fl.k} className="dfield"><span>{fl.label}</span><textarea rows={4} value={String(val ?? '')} onChange={(e) => set(fl.k, e.target.value)} />{err}</label>
        if (fl.type === 'select') {
          const none = fl.none !== undefined
          const groups = [...new Set((fl.options ?? []).map((o) => o.group ?? ''))]
          return (
            <label key={fl.k} className={'dfield' + (fl.wide ? ' wide' : '')}><span>{fl.label}</span>
              <select value={String(val ?? '')} onChange={(e) => set(fl.k, fl.num ? Number(e.target.value) : e.target.value)}>
                {none && <option value={fl.num ? 0 : fl.zero ?? ''}>— {fl.none} —</option>}
                {groups.map((g) => { const os = (fl.options ?? []).filter((o) => (o.group ?? '') === g); const list = os.map((o) => <option key={String(o.id)} value={String(o.id)}>{o.name}</option>); return g ? <optgroup key={g} label={g}>{list}</optgroup> : list })}
              </select>{err}</label>)
        }
        if (fl.type === 'readonly') return <label key={fl.k} className="dfield"><span>{fl.label}</span><input type="text" readOnly value={String(val ?? '')} onFocus={(e) => e.currentTarget.select()} /></label>
        return <label key={fl.k} className={'dfield' + (fl.wide ? ' wide' : '')}><span>{fl.label}</span><input type={fl.type === 'color' ? 'color' : fl.type === 'number' ? 'number' : fl.type === 'date' ? 'date' : fl.type === 'time' ? 'time' : 'text'} step="any" readOnly={fl.readonly && !isNew} value={String(val ?? '')} onChange={(e) => set(fl.k, e.target.value)} />{fl.help && <small className="muted">{fl.help}</small>}{err}</label>
}

/* the forms of a help topic: which ones are attached and which of their fields are switched on */
function TopicForms({ extra, v, set }: { extra: NonNullable<Item['extra']>; v: Record<string, unknown>; set: (k: string, x: unknown) => void }) {
  const attached = (v.forms as number[]) ?? []
  const enabled = (v.fields as number[]) ?? []
  const byId = new Map(extra.forms.map((x) => [x.id, x]))
  const addable = extra.forms.filter((x) => !attached.includes(x.id) && x.type !== 'T')
  const toggle = (fid: number, on: boolean) => set('fields', on ? [...enabled, fid] : enabled.filter((x) => x !== fid))
  return (
    <>
      <p className="muted">{t('Forms add their fields to the new ticket form for this help topic.')}</p>
      {attached.map((id) => {
        const F = byId.get(id)
        if (!F) return null
        return (
          <div key={id} className="dfield">
            <h3>{F.title}{F.type !== 'T' && <button type="button" className="btn danger" style={{ marginInlineStart: 12 }} onClick={() => { set('forms', attached.filter((x) => x !== id)); set('fields', enabled.filter((x) => !F.fields.some((y) => y.id === x))) }}>{t('Remove')}</button>}</h3>
            <table className="utable"><thead><tr><th>{t('Enable')}</th><th>{t('Label')}</th><th>{t('Type')}</th><th>{t('Visibility')}</th><th>{t('Variable')}</th></tr></thead>
              <tbody>{F.fields.map((x) => (
                <tr key={x.id}><td><input type="checkbox" checked={enabled.includes(x.id)} onChange={(e) => toggle(x.id, e.target.checked)} /></td><td>{x.label}</td><td>{x.type}</td><td>{x.visibility}</td><td>{x.name}</td></tr>))}</tbody></table>
          </div>)
      })}
      <select aria-label={t('Add a custom form')} value="" onChange={(e) => { const F = byId.get(Number(e.target.value)); if (F) { set('forms', [...attached, F.id]); set('fields', [...new Set([...enabled, ...F.fields.map((y) => y.id)])]) } }}>
        <option value="">— {t('Add a custom form')} —</option>{addable.map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}
      </select>
    </>
  )
}

type Avail = { path: string; name: string; description: string; version: string; ok: boolean; need: string }
function Available({ list, csrf, reload, say }: { list: Avail[]; csrf: string; reload: () => void; say: (n: { message?: string; warn?: string }) => void }) {
  const [err, setErr] = useState('')
  async function install(path: string) {
    setErr('')
    try { say(await adminSend<{ message?: string }>('manageplugininstall', csrf, { path })); reload() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  if (!list.length) return null
  return (
    <div className="issue-card"><strong>{t('Install a new plugin')}</strong>
      <p className="muted">{t('To add a plugin into the system, download and place the plugin into the include/plugins folder. Once in there, it will show up in this list.')}</p>
      {err && <p className="error" role="alert">{err}</p>}
      <table className="utable"><tbody>{list.map((a) => (
        <tr key={a.path}><td><strong>{a.name}</strong><div className="muted">{a.description}</div><div className="muted">{t('Version')}: {a.version}</div></td>
          <td style={{ width: 120 }}>{a.ok ? <button type="button" className="btn" onClick={() => install(a.path)}>{t('Install')}</button> : <span className="error">{t('Requires osTicket %s+', a.need)}</span>}</td></tr>))}</tbody></table>
    </div>
  )
}

/* the instances of a plugin: each has its own settings */
function Instances({ pid, extra, csrf }: { pid: number; extra: { instances: { id: number; name: string; enabled: boolean }[]; warn: string }; csrf: string }) {
  const [sel, setSel] = useState<number[]>([])
  const [err, setErr] = useState('')
  async function act(action: string) {
    setErr('')
    try { await adminSend('managepluginmass', csrf, { id: pid, action, ids: sel }); location.reload() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  return (
    <div className="dfield">
      <h3>{t('Instances (%d)', extra.instances.length)}</h3>
      {extra.warn && <p className="error">{extra.warn}</p>}
      {err && <p className="error" role="alert">{err}</p>}
      <table className="utable"><tbody>
        {extra.instances.map((i) => (
          <tr key={i.id}><td className="ck"><input type="checkbox" aria-label={t('Select')} checked={sel.includes(i.id)} onChange={(e) => setSel(e.target.checked ? [...sel, i.id] : sel.filter((x) => x !== i.id))} /></td>
            <td><a href={`#/admin/manage/plugin/${pid}/instance/${i.id}`}><strong>{i.name}</strong></a></td><td>{i.enabled ? t('Enabled') : t('Disabled')}</td></tr>))}
        {!extra.instances.length && <tr><td className="muted">{t('No instances yet')}</td></tr>}
      </tbody></table>
      <div className="row">
        <a className="btn" href={`#/admin/manage/plugin/${pid}/instance/new`}>＋ {t('Add New Instance')}</a>
        <button type="button" className="btn" disabled={!sel.length} onClick={() => act('enable')}>{t('Enable')}</button>
        <button type="button" className="btn" disabled={!sel.length} onClick={() => act('disable')}>{t('Disable')}</button>
        <button type="button" className="btn danger" disabled={!sel.length} onClick={() => act('delete')}>{t('Delete')}</button>
      </div>
    </div>
  )
}

/* a schedule: its entries (when it is open), the holiday schedules it follows, a copy of it, and the working-hours diagnostic */
type SchedExtra = { entries: { id: number; name: string; desc: string; updated: string }[]; bizhrs: boolean; holidays: { id: number; name: string; n: number }[]; tz: string }
function ScheduleExtras({ sid, extra, v, set, csrf }: { sid: number; extra: SchedExtra; v: Record<string, unknown>; set: (k: string, x: unknown) => void; csrf: string }) {
  const [sel, setSel] = useState<number[]>([])
  const [err, setErr] = useState('')
  const [open, setOpen] = useState(false)
  const hol = ((v.holidays as number[]) ?? [])
  async function del() {
    if (!confirm(t('Delete the selected items? This cannot be undone.'))) return
    setErr('')
    try { await adminSend('managescheduleentries', csrf, { id: sid, ids: sel }); location.reload() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  return (
    <>
      <div className="dfield">
        <h3>{t('Entries')} ({extra.entries.length})</h3>
        <p className="muted">{t('All times are in %s timezone', extra.tz || t('Floating'))}</p>
        {err && <p className="error" role="alert">{err}</p>}
        <table className="utable"><thead><tr><th className="ck" /><th>{t('Name')}</th><th>{t('Repeats')}</th><th>{t('Updated')}</th></tr></thead><tbody>
          {extra.entries.map((e) => (
            <tr key={e.id}><td className="ck"><input type="checkbox" aria-label={t('Select')} checked={sel.includes(e.id)} onChange={(x) => setSel(x.target.checked ? [...sel, e.id] : sel.filter((y) => y !== e.id))} /></td>
              <td><a href={`#/admin/manage/schedule/${sid}/entry/${e.id}`}><strong>{e.name}</strong></a></td><td>{e.desc}</td><td>{e.updated}</td></tr>))}
          {!extra.entries.length && <tr><td colSpan={4} className="muted">{t('Nothing here yet')}</td></tr>}
        </tbody></table>
        <div className="row">
          <a className="btn" href={`#/admin/manage/schedule/${sid}/entry/new`}>＋ {t('Add New Entry')}</a>
          <button type="button" className="btn danger" disabled={!sel.length} onClick={del}>{t('Delete')}</button>
          <a className="btn" href={`#/admin/manage/schedule/new/clone/${sid}`}>{t('Clone')}</a>
          {extra.bizhrs && <button type="button" className="btn" onClick={() => setOpen(!open)}>{t('Diagnostic')}</button>}
        </div>
      </div>
      {open && <Diagnostic sid={sid} />}
      {extra.bizhrs && (
        <fieldset className="dfield"><legend>{t('Check all Holiday Schedules applicable to this schedule')}</legend>
          {extra.holidays.map((h) => (
            <label className="check" key={h.id}><input type="checkbox" checked={hol.includes(h.id)} onChange={(e) => set('holidays', e.target.checked ? [...hol, h.id] : hol.filter((x) => x !== h.id))} /> <a href={`#/admin/manage/schedule/${h.id}`}>{h.name}</a> <span className="muted">({h.n})</span></label>))}
          {!extra.holidays.length && <p className="muted">{t('Nothing here yet')}</p>}
        </fieldset>)}
    </>
  )
}

function Diagnostic({ sid }: { sid: number }) {
  const now = new Date(); const pad = (n: number) => String(n).padStart(2, '0')
  const [date, setDate] = useState(`${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T${pad(now.getHours())}:${pad(now.getMinutes())}`)
  const [hours, setHours] = useState('24')
  const [out, setOut] = useState<string[] | null>(null)
  const [err, setErr] = useState('')
  async function run() {
    setErr('')
    try { setOut((await adminGet<{ timeline: string[] }>('managediagnostic', { id: sid, date, hours })).timeline) } catch (e) { setOut(null); setErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  return (
    <div className="dfield"><h3>{t('Timeline Diagnostics')}</h3>
      <div className="row">
        <label>{t('Date Time')} <input type="datetime-local" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        <label>{t('Hours')} <input type="number" min="0" step="any" value={hours} onChange={(e) => setHours(e.target.value)} /></label>
        <button type="button" className="btn" onClick={run}>{t('Apply')}</button>
      </div>
      {err && <p className="error" role="alert">{err}</p>}
      {out && <><strong>{t('Working Hours Timeline')}</strong><ul>{out.map((l, i) => <li key={i}><code>{l.replace(/\s+/g, ' ')}</code></li>)}</ul></>}
    </div>
  )
}

/* the fields of a custom form, or the properties of a custom list: label, type, name, and the settings of each field */
type EditorExtra = { editor: boolean; fields: FRow[]; types: { id: string; name: string; group: string; add: boolean }[]; modes: { id: string; name: string }[]; isList: boolean; notes: boolean; newCount: number; items?: boolean; abbrev?: boolean; allowAdd?: boolean; manual?: boolean; plural?: string }
function FieldsEditor({ res, id, extra, v, set, fe }: { res: string; id?: number; extra: EditorExtra; v: Record<string, unknown>; set: (k: string, x: unknown) => void; fe: Record<string, string> }) {
  useEffect(() => {
    if (v.fieldrows === undefined) {
      set('fieldrows', extra.fields)
      set('newfields', [])
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  // the server reads "fields" (the rows) and "newfields"; keep a copy under that name
  const rows = ((v.fieldrows as FRow[]) ?? []).slice().sort((a, b) => a.sort - b.sort)
  const news = (v.newfields as NRow[]) ?? []
  const save = (next: FRow[]) => { set('fieldrows', next); set('fields', next.map((r) => ({ ...r, del: !!r.remove }))) }
  const put = (rid: number, p: Partial<FRow>) => save(((v.fieldrows as FRow[]) ?? []).map((r) => (r.id === rid ? { ...r, ...p } : r)))
  const putNew = (i: number, p: Partial<NRow>) => set('newfields', news.map((r, k) => (k === i ? { ...r, ...p } : r)))
  return (
    <div className="dfield">
      <h3>{extra.isList ? t('Item Properties') : t('Form Fields')}</h3>
      <FormBlocks res={res} id={id} isList={extra.isList} rows={rows} news={news} types={extra.types} modes={extra.modes} errors={fe}
        put={put} putNew={putNew} setNews={(n) => set('newfields', n)}
        setOrder={(ids) => save(((v.fieldrows as FRow[]) ?? []).map((r) => ({ ...r, sort: ids.indexOf(r.id) + 1 })))} />
    </div>
  )
}

type LItem = { id: number; value: string; abbrev: string; enabled: boolean; sort: number; props: string[]; deletable: boolean }
function ListItems({ lid, extra, csrf }: { lid: number; extra: EditorExtra; csrf: string }) {
  const [p, setP] = useState(1)
  const { data, reload } = useLoad<{ rows: LItem[]; heads: string[]; total: number; pages: number }>(() => adminGet('managelistitems', { id: lid, p }), [lid, p])
  const [sel, setSel] = useState<number[]>([])
  const [sorts, setSorts] = useState<Record<number, string>>({})
  const [err, setErr] = useState('')
  const [info, setInfo] = useState('')
  const [imp, setImp] = useState(false)
  const [pasted, setPasted] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const run = async (fn: () => Promise<unknown>, ok = '') => { setErr(''); setInfo(''); try { await fn(); setInfo(ok); setSel([]); reload() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) } }
  const mass = (action: string) => {
    if (action === 'delete' && !confirm(t('Delete the selected items? This cannot be undone.'))) return
    void run(() => adminSend('managelistitemsmass', csrf, { id: lid, action, ids: sel }))
  }
  if (!data) return <SkPage />
  return (
    <div className="dfield">
      <h3>{t('Items (%d)', data.total)}</h3>
      {err && <p className="error" role="alert">{err}</p>}{info && <p className="muted">{info}</p>}
      <table className="utable"><thead><tr><th className="ck" /><th>{t('Value')}</th>{extra.abbrev && <th>{t('Abbreviation')}</th>}{data.heads.map((h) => <th key={h}>{h}</th>)}<th>{t('Status')}</th>{extra.manual && <th>{t('Sort')}</th>}</tr></thead><tbody>
        {data.rows.map((r) => (
          <tr key={r.id}>
            <td className="ck"><input type="checkbox" aria-label={t('Select')} checked={sel.includes(r.id)} onChange={(e) => setSel(e.target.checked ? [...sel, r.id] : sel.filter((x) => x !== r.id))} /></td>
            <td><a href={`#/admin/manage/list/${lid}/item/${r.id}`}><strong>{r.value}</strong></a></td>
            {extra.abbrev && <td>{r.abbrev}</td>}
            {r.props.map((x, i) => <td key={i}>{x}</td>)}
            <td>{r.enabled ? t('Enabled') : t('Disabled')}</td>
            {extra.manual && <td><input type="number" style={{ width: 70 }} aria-label={t('Sort')} value={sorts[r.id] ?? r.sort} onChange={(e) => setSorts({ ...sorts, [r.id]: e.target.value })} /></td>}
          </tr>))}
        {!data.rows.length && <tr><td colSpan={6} className="muted">{t('Nothing here yet')}</td></tr>}
      </tbody></table>
      {data.pages > 1 && <div className="row"><button type="button" className="btn" disabled={p <= 1} onClick={() => setP(p - 1)}>‹</button><span>{p} / {data.pages}</span><button type="button" className="btn" disabled={p >= data.pages} onClick={() => setP(p + 1)}>›</button></div>}
      <div className="row">
        {extra.allowAdd && <a className="btn" href={`#/admin/manage/list/${lid}/item/new`}>＋ {t('Add New Item')}</a>}
        {extra.allowAdd && <button type="button" className="btn" onClick={() => setImp(!imp)}>{t('Import Items')}</button>}
        <button type="button" className="btn" disabled={!sel.length} onClick={() => mass('enable')}>{t('Enable')}</button>
        <button type="button" className="btn" disabled={!sel.length} onClick={() => mass('disable')}>{t('Disable')}</button>
        <button type="button" className="btn danger" disabled={!sel.length} onClick={() => mass('delete')}>{t('Delete')}</button>
        {extra.manual && <button type="button" className="btn" onClick={() => run(() => adminSend('managelistitemsmass', csrf, { id: lid, action: 'sort', sorts }), t('Saved'))}>{t('Save order')}</button>}
      </div>
      {imp && (
        <div className="issue-card">
          <p className="muted">{t('Paste one item per line (value, abbreviation, properties), or choose a CSV file.')}</p>
          <textarea rows={5} value={pasted} onChange={(e) => setPasted(e.target.value)} aria-label={t('Import Items')} />
          <input type="file" accept=".csv,text/csv,text/plain" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <button type="button" className="btn" disabled={!pasted && !file} onClick={() => run(async () => { const r = await adminSendForm<{ message?: string }>('managelistimport', csrf, { id: lid, pasted }, file ? [file] : []); setInfo(r.message ?? ''); setPasted(''); setFile(null); setImp(false) }, '')}>{t('Import')}</button>
        </div>)}
    </div>
  )
}

/* a ticket filter: the rules that decide when it applies and the actions it takes */
type Rule = { w: string; h: string; v: string }
type FAction = { ref: string; type: string; name: string; fields: Field[]; values: Record<string, unknown> }
type FilterExtra = { matches: { group: string; items: { id: string; name: string }[] }[]; matchTypes: { id: string; name: string }[]; actionTypes: (Omit<FAction, 'ref' | 'values'> & { group: string; multi: boolean; values: Record<string, unknown> })[] }
function FilterRules({ extra, v, set, fe }: { extra: FilterExtra; v: Record<string, unknown>; set: (k: string, x: unknown) => void; fe: Record<string, string> }) {
  const rules = (v.rules as Rule[]) ?? []
  const put = (i: number, p: Partial<Rule>) => set('rules', rules.map((r, k) => (k === i ? { ...r, ...p } : r)))
  return (
    <div className="dfield">
      <p className="muted">{t('Rules are applied based on the criteria.')}</p>
      <Fe e={fe.rules} />
      {rules.map((r, i) => (
        <div className="row" key={i}>
          <select aria-label={t('Rule')} value={r.w} onChange={(e) => put(i, { w: e.target.value })}>
            <option value="">— {t('Select One')} —</option>
            {extra.matches.map((g) => <optgroup key={g.group} label={g.group}>{g.items.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</optgroup>)}
          </select>
          <select aria-label={t('Match type')} value={r.h} onChange={(e) => put(i, { h: e.target.value })}>
            <option value="0">— {t('Select One')} —</option>
            {extra.matchTypes.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
          <input type="text" aria-label={t('Value')} value={r.v} onChange={(e) => put(i, { v: e.target.value })} />
          <button type="button" className="btn" onClick={() => set('rules', rules.filter((_, k) => k !== i))}>{t('clear')}</button>
          <Fe e={fe['rule_' + i]} />
        </div>))}
      <button type="button" className="btn" onClick={() => set('rules', [...rules, { w: '', h: '0', v: '' }])}>＋ {t('Add Rule')}</button>
    </div>
  )
}

function FilterActions({ extra, v, set }: { extra: FilterExtra; v: Record<string, unknown>; set: (k: string, x: unknown) => void }) {
  const acts = (v.actions as FAction[]) ?? []
  const live = acts.filter((a) => a.ref[0] !== 'D')
  const used = new Set(live.map((a) => a.type))
  const groups = [...new Set(extra.actionTypes.map((x) => x.group))]
  const edit = (idx: number, k: string, x: unknown) => set('actions', acts.map((a, i) => (i === idx ? { ...a, values: { ...a.values, [k]: x } } : a)))
  const drop = (idx: number) => {
    if (!confirm(t('You sure?'))) return
    set('actions', acts.flatMap((a, i) => (i !== idx ? [a] : a.ref[0] === 'N' ? [] : [{ ...a, ref: 'D' + a.ref.slice(1) }])))
  }
  return (
    <div className="dfield">
      <p className="muted">{t('Can be overridden by other filters depending on processing order.')} {t('Actions are executed in the order declared below')}</p>
      {acts.map((a, i) => a.ref[0] === 'D' ? null : (
        <div className="issue-card" key={a.ref + i}>
          <strong>{a.name}</strong> <button type="button" className="btn danger" aria-label={t('Delete')} onClick={() => drop(i)}>🗑</button>
          {a.fields.map((fl) => <FieldView key={fl.k} fl={fl} v={a.values} set={(k, x) => edit(i, k, x)} fe={{}} isNew={false} />)}
        </div>))}
      <select aria-label={t('Select an Action')} value="" onChange={(e) => { const x = extra.actionTypes.find((y) => y.type === e.target.value); if (x) set('actions', [...acts, { ref: 'N' + x.type, type: x.type, name: x.name, fields: x.fields, values: { ...x.values } }]) }}>
        <option value="">— {t('Select an Action')} —</option>
        {groups.map((g) => <optgroup key={g} label={g}>{extra.actionTypes.filter((x) => x.group === g).map((x) => <option key={x.type} value={x.type} disabled={used.has(x.type) && !x.multi}>{x.name}</option>)}</optgroup>)}
      </select>
    </div>
  )
}

/* how an email signs in to its mailbox or SMTP server: pick a type, then set it up (basic: user and password; OAuth2: the provider's settings, then its consent screen) */
function AuthField({ fl, v, set, fe, ctx }: { fl: Field; v: Record<string, unknown>; set: (k: string, x: unknown) => void; fe: Record<string, string>; ctx?: { id?: number; csrf: string } }) {
  const val = String(v[fl.k] ?? '')
  const [open, setOpen] = useState(false)
  const needs = !['', 'none', 'mailbox'].includes(val)
  return (
    <div className="dfield"><span>{fl.label}</span>
      <div className="row">
        <select value={val} onChange={(e) => set(fl.k, e.target.value)}>
          <option value="">— {fl.none} —</option>
          {(fl.options ?? []).map((o) => <option key={String(o.id)} value={String(o.id)}>{o.name}</option>)}
        </select>
        {needs && ctx?.id && <button type="button" className="btn" onClick={() => setOpen(true)}>{t('Config')}</button>}
      </div>
      <Fe e={fe[fl.k]} />
      {open && ctx?.id && <AuthDialog id={ctx.id} csrf={ctx.csrf} type={fl.account!} auth={val} form={v} onClose={() => setOpen(false)} />}
    </div>
  )
}

function AuthDialog({ id, csrf, type, auth, form, onClose }: { id: number; csrf: string; type: string; auth: string; form: Record<string, unknown>; onClose: () => void }) {
  const [d, setD] = useState<{ title: string; notice: string; fields: Field[]; values: Record<string, unknown> } | null>(null)
  const [vals, setVals] = useState<Record<string, unknown>>({})
  const [err, setErr] = useState('')
  const f = useForm('managesaveemailauth', csrf, '')
  const body = { id, type, auth, form }
  useEffect(() => { adminSend<typeof d & { csrf: string }>('manageemailauth', csrf, body).then((r) => { setD(r); setVals(r!.values) }).catch((e) => setErr(e instanceof Error ? e.message : t('Something went wrong'))) }, []) // eslint-disable-line react-hooks/exhaustive-deps
  const save = () => f.save({ ...body, values: vals }, (r) => { const go = (r as { redirect?: string }).redirect; if (go) location.href = '/scp/' + go; else onClose() })
  return (
    <Dialog title={d?.title ?? t('Authentication')} onClose={onClose}>
      {d?.notice && <p className="muted">{d.notice}</p>}
      <Notice err={err || f.err} />
      {!d ? <SkPage /> : d.fields.map((fl) => <FieldView key={fl.k} fl={fl} v={vals} set={(k, x) => setVals((c) => ({ ...c, [k]: x }))} fe={f.fe} isNew={false} />)}
      <div className="dfoot"><button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>{auth.startsWith('oauth2') && <button type="button" className="btn danger" onClick={async () => { try { await adminSend('manageemailtoken', csrf, { id, type }); onClose() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) } }}>{t('Delete Token')}</button>}<button type="button" className="send" disabled={f.busy || !d} onClick={save}>{f.busy ? t('Working…') : t('Save')}</button></div>
    </Dialog>
  )
}

/* the message templates of a set: a title opens its editor; the ones the set does not have yet start from the stock text */
function TemplateList({ sid, extra }: { sid: number; extra: { templates: { group: string; code: string; name: string; desc: string; updated: string }[] } }) {
  const groups = [...new Set(extra.templates.map((x) => x.group))]
  return (
    <div className="dfield">
      {groups.map((g) => (
        <div key={g}>
          <h3>{g}</h3><p className="muted">{t('Click on the title to edit.')}</p>
          <ul>{extra.templates.filter((x) => x.group === g).map((x) => (
            <li key={x.code}><a href={`#/admin/manage/tplset/${sid}/tpl/${x.code}`}><strong>{x.name}</strong></a>{x.updated && <span className="muted">, {t('Updated %s', x.updated)}</span>} <small className="muted">{x.desc}</small></li>))}
          </ul>
        </div>))}
    </div>
  )
}

/* the pages (emails and screens) the agents and users settings point at; each opens in the Pages editor */
function SettingsPages({ pages }: { pages: { id: number; title: string; notes: string; updated: string }[] }) {
  return (
    <ul className="dfield">
      {pages.map((p) => <li key={p.id}><a href={`#/admin/manage/page/${p.id}`}><strong>{p.title}</strong></a> <span className="muted">{p.notes}</span><br /><em className="muted">{t('Last Updated %s', p.updated)}</em></li>)}
    </ul>
  )
}

/* the Company tab: logos and login backdrops, each place picking one of the uploaded images */
type LogoSet = { logos: { id: number; url: string; used: boolean }[]; backdrops: { id: number; url: string; used: boolean }[]; defaults: { client: string; staff: string; backdrop: string } }
function Logos({ kind, first, v, set, csrf }: { kind: 'logo' | 'backdrop'; first: LogoSet; v: Record<string, unknown>; set: (k: string, x: unknown) => void; csrf: string }) {
  const [all, setAll] = useState(first)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const rows = kind === 'logo' ? all.logos : all.backdrops
  const cols: [string, string][] = kind === 'logo' ? [['selected-logo', t('Client')], ['selected-logo-scp', t('Staff')], ['selected-logo-dark', t('Staff (dark theme)')]] : [['selected-backdrop', t('Staff')]]
  const used = (id: number) => cols.some(([k]) => Number(v[k]) === id) || rows.find((r) => r.id === id)?.used
  async function up(f: File | undefined) {
    if (!f) return
    setBusy(true); setErr('')
    try { const r = await adminSendForm<{ logos: LogoSet }>('managelogoupload', csrf, { kind }, [f]); setAll(r.logos) } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
    setBusy(false)
  }
  async function del(id: number) {
    if (!confirm(t('Are you sure you want to DELETE %s?', t('selected image')))) return
    setErr('')
    try { const r = await adminSend<{ logos: LogoSet }>('managelogodelete', csrf, { id, kind }); setAll(r.logos) } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  const img = (src: string, alt: string) => <img src={src} alt={alt} style={{ height: kind === 'logo' ? '4em' : '5em', maxWidth: '16em', objectFit: 'contain', boxShadow: '0 0 .4em rgba(0,0,0,.4)', margin: '.3em', verticalAlign: 'middle' }} />
  return (
    <div className="dfield">
      <h3>{kind === 'logo' ? t('System Default Logo') : t('System Default Backdrop')}</h3>
      {err && <p className="error">{err}</p>}
      <table className="utable"><thead><tr>{cols.map(([k, l]) => <th key={k}>{l}</th>)}<th>{kind === 'logo' ? t('Logo') : t('Backdrop')}</th></tr></thead><tbody>
        <tr>{cols.map(([k, l]) => <td key={k}><input type="radio" aria-label={l} name={k} checked={!Number(v[k])} onChange={() => set(k, '0')} /></td>)}
          <td>{kind === 'logo' ? <>{img(all.defaults.client, t('Default Logo'))}{img(all.defaults.staff, t('Default Logo'))}</> : img(all.defaults.backdrop, t('Default Backdrop'))}</td></tr>
        {rows.map((r) => (
          <tr key={r.id}>{cols.map(([k, l]) => <td key={k}><input type="radio" aria-label={l} name={k} checked={Number(v[k]) === r.id} onChange={() => set(k, String(r.id))} /></td>)}
            <td>{img(r.url, t('Custom Logo'))}{!used(r.id) && <button type="button" className="btn danger" onClick={() => del(r.id)}>{t('Delete')}</button>}</td></tr>))}
      </tbody></table>
      <label className="dfield"><span>{kind === 'logo' ? t('Upload a new logo') : t('Upload a new backdrop')}</span><input type="file" accept="image/*" disabled={busy} onChange={(e) => { up(e.target.files?.[0]); e.target.value = '' }} /></label>
      {kind === 'logo' && <small className="muted">{t('Dark theme logo: choose a logo made for dark backgrounds (for example light text on a transparent background). It is shown in the staff panel when the dark theme is on. With "Automatic" the staff logo is recoloured instead.')}</small>}
    </div>
  )
}

/* the Queues tab of the ticket settings: the order is saved with the form, the rest acts on the queue at once */
type QRow = { id: number; level: number; name: string; creator: string; status: string; created: string; sort: number; default: boolean }
function QueueList({ rows, v, set, csrf }: { rows: QRow[]; v: Record<string, unknown>; set: (k: string, x: unknown) => void; csrf: string }) {
  const [sel, setSel] = useState<number[]>([])
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  const order = (v.qsort ?? {}) as Record<string, number>
  async function act(action: string) {
    if (!sel.length) return
    if (action === 'delete' && !confirm(t('Are you sure you want to DELETE %s?', t('selected queues')))) return
    setErr(''); setMsg('')
    try { const r = await adminSend<{ message?: string }>('managemass&res=queue', csrf, { action, ids: sel }); sessionStorage.setItem('adm-note', r.message ?? ''); location.reload() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
  }
  return (
    <div className="dfield">
      <h3>{t('Ticket Queues')}</h3>
      {msg && <p>{msg}</p>}{err && <p className="error">{err}</p>}
      <p><a className="btn" href="#/admin/manage/queueedit/new">{t('Add New Queue')}</a>{' '}
        <button type="button" className="btn" disabled={!sel.length} onClick={() => act('enable')}>{t('Enable')}</button>{' '}
        <button type="button" className="btn" disabled={!sel.length} onClick={() => act('disable')}>{t('Disable')}</button>{' '}
        <button type="button" className="btn danger" disabled={!sel.length} onClick={() => act('delete')}>{t('Delete')}</button></p>
      <table className="utable"><thead><tr><th className="ck" /><th>{t('Name')}</th><th>{t('Creator')}</th><th>{t('Status')}</th><th>{t('Created')}</th><th>{t('Sort')}</th></tr></thead><tbody>
        {rows.map((r) => (
          <tr key={r.id}><td className="ck"><input type="checkbox" aria-label={r.name} checked={sel.includes(r.id)} onChange={(e) => setSel(e.target.checked ? [...sel, r.id] : sel.filter((x) => x !== r.id))} /></td>
            <td style={{ paddingInlineStart: `${0.6 + r.level * 1.4}em` }}><a href={`#/admin/manage/queueedit/${r.id}`}>{r.name}</a> <small><a href={`#/admin/manage/queueedit/new/sub/${r.id}`}>{t('Add Sub Queue')}</a> · <a href={`#/admin/manage/queueedit/new/clone/${r.id}`}>{t('Clone')}</a></small></td><td>{r.creator}</td><td>{r.status}</td><td>{r.created}</td>
            <td><input type="number" aria-label={t('Sort')} style={{ width: '5em' }} value={order[String(r.id)] ?? r.sort} onChange={(e) => set('qsort', { ...order, [String(r.id)]: Number(e.target.value) })} /></td></tr>))}
      </tbody></table>
    </div>
  )
}
