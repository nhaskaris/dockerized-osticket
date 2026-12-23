import { useEffect, useState, type FormEvent } from 'react'
import { Loading, Notice, useLoad } from './Admin'
import { Dialog } from './Actions'
import { django, hasSession } from './django'
import { t } from './i18n'
import { ManageForm, ManageList } from './Manage'

/* Admin > Manage > Plugins. Plugins of the Django backend are .zip files; without a Django session the classic list is shown. */

type Summary = {
  id: string; name: string; version: string; description: string; author: string; enabled: boolean; instances: number
  enabled_instances: number; error: string; previous_version: string | null
}
type Setting = { key: string; type: 'text' | 'textarea' | 'bool' | 'number' | 'choice' | 'secret'; label: string; hint?: string; required?: boolean; default?: unknown; choices?: Record<string, string> }
type Instance = { id: number; name: string; enabled: boolean; settings: Record<string, unknown> }
type Detail = Summary & { settings: Setting[]; reacts_to: string[]; instance_list: Instance[] }
type Preview = { token: string; id: string; name: string; version: string; description: string; author: string; reacts_to: string[]; replaces_version: string | null }
type Template = { id: string; name: string; description: string }

async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await django<T>(method, path, body)
  if (r === undefined) { location.href = '/scp/login.php'; throw new Error(t('Session expired')) }
  return r
}
const BASE = '#/admin/manage/plugin'
const slug = (s: string) => s.toLowerCase().normalize('NFD').replace(/[^a-z0-9]+/g, '-').replace(/^[^a-z]+|-+$/g, '').slice(0, 40).replace(/-+$/, '')

// the words the server sends, listed here so that they are part of the translation catalogue
const words = (): Record<string, string> => ({
  'Do something on a ticket': t('Do something on a ticket'),
  'Add a collaborator when a new ticket has a certain value in a field': t('Add a collaborator when a new ticket has a certain value in a field'),
  'Send a notification': t('Send a notification'),
  'Call another service when a ticket is opened': t('Call another service when a ticket is opened'),
  'Check before saving': t('Check before saving'),
  'Refuse new tickets whose subject holds certain words': t('Refuse new tickets whose subject holds certain words'),
  'A ticket was opened (by an agent, a user or by e-mail)': t('A ticket was opened (by an agent, a user or by e-mail)'),
  'A ticket was closed': t('A ticket was closed'),
  'A closed ticket was opened again': t('A closed ticket was opened again'),
  'A ticket was given to an agent or a team': t('A ticket was given to an agent or a team'),
  'A ticket moved to another department': t('A ticket moved to another department'),
  'A field or the owner of a ticket was changed': t('A field or the owner of a ticket was changed'),
  'An agent replied to the user': t('An agent replied to the user'),
  'The user wrote on an existing ticket': t('The user wrote on an existing ticket'),
  'An agent added an internal note': t('An agent added an internal note'),
  'Something was changed in the help desk, or someone signed in or out': t('Something was changed in the help desk, or someone signed in or out'),
  'A ticket is about to be opened: change its subject, or refuse it': t('A ticket is about to be opened: change its subject, or refuse it'),
  "An agent's reply is about to be posted: refuse it": t("An agent's reply is about to be posted: refuse it"),
  'Someone chooses a new password: refuse it': t('Someone chooses a new password: refuse it'),
  'Someone tries to sign in, or a guest opens a ticket: refuse it (captcha)': t('Someone tries to sign in, or a guest opens a ticket: refuse it (captcha)'),
  'The password was right: ask for a new one': t('The password was right: ask for a new one'),
  'Signs in whoever the web server in front has authenticated': t('Signs in whoever the web server in front has authenticated'),
  'Shows something on the sign-in screens': t('Shows something on the sign-in screens'),
})

export default function Plugins({ id }: { id?: string }) {
  const [onBackend, setOnBackend] = useState<boolean | null>(null)
  useEffect(() => { void hasSession().then(setOnBackend) }, [])
  if (onBackend === null) return <Loading error="" />
  if (!onBackend) return Number(id) || id === 'new' ? <ManageForm res="plugin" id={Number(id) || undefined} /> : <ManageList res="plugin" />
  return id ? <PluginPage id={id} /> : <PluginList />
}

async function copy(text: string) {
  try { await navigator.clipboard.writeText(text); return } catch { /* plain http: no clipboard API */ }
  const area = document.createElement('textarea')
  area.value = text
  document.body.appendChild(area)
  area.select()
  document.execCommand('copy')
  area.remove()
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false)
  return <button type="button" className="btn" onClick={async () => { await copy(text); setDone(true); setTimeout(() => setDone(false), 2000) }}>{done ? t('Copied') : label}</button>
}

// an error with what a coding agent needs to fix it (written in English for the agent)
function PluginError({ error, where }: { error: string; where: string }) {
  if (!error) return null
  return (
    <div className="state err plug-err" role="alert">
      <span>{t(error)}</span>
      <CopyButton label={t('Copy for your agent')} text={`${where} failed with this error:\n\n${error}\n\nFix the plugin in this folder (AGENTS.md says how), run "python3 -m osticket_plugin test ." and pack it again.`} />
    </div>
  )
}

const state = (p: Summary) => (!p.enabled ? t('Disabled') : p.enabled_instances ? t('Enabled') : t('Enabled, no active instance'))

function State({ plugin }: { plugin: Summary }) {
  return <span className={'badge ' + (plugin.enabled && plugin.enabled_instances ? 'open' : 'closed')}>{state(plugin)}</span>
}

function shown(s: Setting, value: unknown) {
  if (s.type === 'bool') return value ? t('Yes') : t('No')
  if (s.type === 'secret') return (value as { set?: boolean } | undefined)?.set ? '••••••••' : '—'
  const text = String(value ?? '')
  return (s.type === 'choice' ? s.choices?.[text] : text) || '—'
}

function PluginList() {
  const { data, error, reload } = useLoad(() => api<{ enabled: boolean; results: Summary[] }>('GET', '/plugins'), [])
  const [sel, setSel] = useState<string[]>([])
  const [dialog, setDialog] = useState<'new' | 'upload' | 'delete' | null>(null)
  const [err, setErr] = useState('')
  if (!data) return <Loading error={error} />
  async function bulk(action: 'enable' | 'disable' | 'delete') {
    setErr(''); setDialog(null)
    try {
      const r = await api<{ failed: { id: string; detail: string }[] }>('POST', '/plugins/bulk', { action, ids: sel })
      if (r.failed.length) setErr(r.failed.map((f) => `${f.id}: ${t(f.detail)}`).join(' '))
      setSel([]); reload()
    } catch (e) { setErr((e as Error).message) }
  }
  return (
    <div className="users admin plugins">
      <div className="usershead"><h1>{t('Plugins')}<span className="count">{data.results.length}</span></h1>
        {data.enabled && <div className="headact">
          <button type="button" className="btn" onClick={() => setDialog('upload')}>{t('Upload plugin')}</button>
          <button type="button" className="send" onClick={() => setDialog('new')}>＋ {t('New plugin')}</button>
        </div>}
      </div>
      <Notice err={err} warn={data.enabled ? '' : t('Plugins are switched off on this server (OST_PLUGINS_ENABLED=0)')} />
      <table className="utable">
        <thead><tr>
          <th className="ck"><input type="checkbox" aria-label={t('Select all')} checked={!!data.results.length && sel.length === data.results.length} onChange={(e) => setSel(e.target.checked ? data.results.map((p) => p.id) : [])} /></th>
          <th>{t('Name')}</th><th>{t('Version')}</th><th>{t('Status')}</th><th>{t('Instances')}</th>
        </tr></thead>
        <tbody>
          {data.results.map((p) => (
            <tr key={p.id} className={sel.includes(p.id) ? 'on' : ''}>
              <td className="ck"><input type="checkbox" aria-label={t('Select')} checked={sel.includes(p.id)} onChange={(e) => setSel(e.target.checked ? [...sel, p.id] : sel.filter((x) => x !== p.id))} /></td>
              <td><a href={`${BASE}/${p.id}`}><strong>{p.name}</strong></a><div className="muted">{p.description}</div>{p.error && <small className="error">{t(p.error)}</small>}</td>
              <td>{p.version}</td><td><State plugin={p} /></td><td>{p.instances}</td>
            </tr>))}
          {!data.results.length && <tr><td colSpan={5} className="muted">{t('No plugins yet. Start from a template or upload a .zip.')}</td></tr>}
        </tbody>
      </table>
      {!!sel.length && <div className="row plug-bulk">
        <span className="muted">{t('%d selected', sel.length)}</span>
        <button type="button" className="btn" onClick={() => bulk('enable')}>{t('Enable')}</button>
        <button type="button" className="btn" onClick={() => bulk('disable')}>{t('Disable')}</button>
        <button type="button" className="btn danger" onClick={() => setDialog('delete')}>{t('Delete')}</button>
      </div>}
      {dialog === 'new' && <NewPlugin onClose={() => { setDialog(null); reload() }} />}
      {dialog === 'upload' && <Dialog title={t('Upload plugin')} onClose={() => setDialog(null)}><Upload /></Dialog>}
      {dialog === 'delete' && <Confirm title={t('Delete')} text={t('The selected plugins, their settings and their instances are deleted.')} onClose={() => setDialog(null)} onYes={() => bulk('delete')} />}
    </div>
  )
}

function Confirm({ title, text, onClose, onYes }: { title: string; text: string; onClose: () => void; onYes: () => void }) {
  return (
    <Dialog title={title} onClose={onClose}>
      <p>{text}</p>
      <div className="dfoot"><button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button><button type="button" className="send danger" onClick={onYes}>{title}</button></div>
    </Dialog>
  )
}

/* choose a .zip, read what it is, confirm with your password */
function Upload() {
  const [found, setFound] = useState<Preview | null>(null)
  const [password, setPassword] = useState('')
  const [err, setErr] = useState('')
  const [passwordErr, setPasswordErr] = useState('')
  const [busy, setBusy] = useState(false)
  async function send(file: File) {
    setErr(''); setFound(null); setBusy(true)
    const body = new FormData()
    body.append('file', file)
    try { setFound(await api<Preview>('POST', '/plugins', body)) } catch (e) { setErr((e as Error).message) }
    setBusy(false)
  }
  async function install(e: FormEvent) {
    e.preventDefault()
    if (!found) return
    setErr(''); setPasswordErr(''); setBusy(true)
    try {
      await api('POST', `/plugins/${found.id}/install`, { token: found.token, password })
      location.hash = `${BASE}/${found.id}`
    } catch (x) {
      const fields = (x as { errors?: Record<string, string[]> }).errors
      if (fields?.password) setPasswordErr(t(fields.password[0]))
      else setErr((x as Error).message)
      setBusy(false)
    }
  }
  return (
    <>
      <label className="plug-drop" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) void send(f) }}>
        <span>{busy && !found ? t('Checking…') : t('Drop the plugin .zip here or choose a file')}</span>
        <input type="file" accept=".zip,application/zip" onChange={(e) => { const f = e.target.files?.[0]; if (f) void send(f); e.target.value = '' }} />
      </label>
      <PluginError error={err} where="Uploading the plugin .zip" />
      {found && <form onSubmit={install} className="plug-preview">
        <strong>{found.name}</strong> <span className="muted">{found.version}{found.author && ' · ' + found.author}</span>
        <p>{found.description}</p>
        <Reacts list={found.reacts_to} />
        {found.replaces_version && <p className="muted">{t('Replaces version %s. Its settings are kept.', found.replaces_version)}</p>}
        <p className="muted">{t('A plugin runs on the server and can read ticket data. Install only code you trust.')}</p>
        <label className="dfield"><span>{t('Your password')}</span>
          <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          {passwordErr && <small className="error" role="alert">{passwordErr}</small>}
        </label>
        <div className="dfoot"><button type="submit" className="send" disabled={busy}>{busy ? t('Working…') : t('Install')}</button></div>
      </form>}
    </>
  )
}

function Reacts({ list }: { list: string[] }) {
  const said = words()
  return list.length ? <><span className="muted">{t('What it does')}</span><ul>{list.map((x) => <li key={x}>{said[x] ?? x}</li>)}</ul></> : null
}

/* templates on the left; on the right the starter kit, the prompt for a coding agent and the upload */
function NewPlugin({ onClose }: { onClose: () => void }) {
  const { data, error } = useLoad(() => api<{ results: Template[]; prompt: string }>('GET', '/plugins/templates'), [])
  const [template, setTemplate] = useState('ticket-action')
  const [name, setName] = useState('')
  const [ownId, setOwnId] = useState<string | null>(null)
  const [wish, setWish] = useState('')
  const id = ownId ?? (slug(name) || 'my-plugin')
  const goodId = /^[a-z][a-z0-9-]{1,38}[a-z0-9]$/.test(id)
  const prompt = (data?.prompt ?? '').replace('<describe what you want>', wish.trim() || '<describe what you want>')
  const kit = '/api/v1/plugins/starter-kit?' + new URLSearchParams({ template, id, name: name.trim() || id })
  const said = words()
  return (
    <div className="modal plug-modal" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }} onKeyDown={(e) => { if (e.key === 'Escape') onClose() }}>
      <div className="dialog plug-new" role="dialog" aria-modal="true" aria-label={t('New plugin')}>
        <div className="plug-head"><h2>{t('New plugin')}</h2><button type="button" className="btn" onClick={onClose}>{t('Close')}</button></div>
        <Notice err={error} />
        <div className="plug-cols">
          <fieldset className="plug-templates">
            <legend>{t('1. Pick a template')}</legend>
            {data?.results.map((x) => (
              <label key={x.id} className={'plug-template' + (x.id === template ? ' on' : '')}>
                <input type="radio" name="template" checked={x.id === template} onChange={() => setTemplate(x.id)} />
                <span><strong>{said[x.name] ?? x.name}</strong><small className="muted">{said[x.description] ?? x.description}</small></span>
              </label>))}
          </fieldset>
          <div>
            <h3>{t('2. Download the starter kit')}</h3>
            <label className="dfield"><span>{t('Name')}</span><input value={name} maxLength={100} onChange={(e) => setName(e.target.value)} autoFocus /></label>
            <label className="dfield"><span>{t('Plugin id')}</span><input value={id} maxLength={40} onChange={(e) => setOwnId(e.target.value)} />
              {!goodId && <small className="error">{t('The id is 3 to 40 lower-case letters, digits and dashes, starting with a letter')}</small>}</label>
            {goodId ? <a className="btn" href={kit} download={`${id}-starter.zip`}>⬇ {t('Download starter kit')}</a> : <button type="button" className="btn" disabled>⬇ {t('Download starter kit')}</button>}
            <h3>{t('3. Ask your coding agent')}</h3>
            <label className="dfield"><span>{t('What should the plugin do?')}</span><textarea rows={3} value={wish} onChange={(e) => setWish(e.target.value)} /></label>
            <pre className="plug-prompt">{prompt}</pre>
            <CopyButton label={t('Copy prompt')} text={prompt} />
            <h3>{t('4. Upload the .zip')}</h3>
            <Upload />
          </div>
        </div>
      </div>
    </div>
  )
}

function PluginPage({ id }: { id: string }) {
  const { data, error, reload } = useLoad(() => api<Detail>('GET', `/plugins/${encodeURIComponent(id)}`), [id])
  const [edit, setEdit] = useState<Instance | 'new' | null>(null)
  const [ask, setAsk] = useState<{ title: string; text: string; run: () => Promise<unknown> } | null>(null)
  const [upload, setUpload] = useState(false)
  const [err, setErr] = useState('')
  if (!data) return <Loading error={error} />
  const p = data
  async function act(run: () => Promise<unknown>) {
    setErr(''); setAsk(null)
    try { await run(); reload() } catch (e) { setErr((e as Error).message) }
  }
  const bulk = (action: string) => api('POST', '/plugins/bulk', { action, ids: [p.id] })
  return (
    <div className="users admin plugins">
      <p className="plug-back"><a href={BASE}>‹ {t('Plugins')}</a></p>
      <div className="usershead"><h1>{p.name}<State plugin={p} /></h1>
        <div className="headact">
          <button type="button" className={p.enabled ? 'btn' : 'send'} onClick={() => act(() => bulk(p.enabled ? 'disable' : 'enable'))}>{p.enabled ? t('Disable') : t('Enable')}</button>
          <button type="button" className="btn" onClick={() => setUpload(true)}>{t('Upload new version')}</button>
          {p.previous_version && <button type="button" className="btn" onClick={() => setAsk({ title: t('Roll back'), text: t('Go back to version %s?', p.previous_version!), run: () => api('POST', `/plugins/${p.id}/rollback`) })}>{t('Roll back')}</button>}
          <button type="button" className="btn danger" onClick={() => setAsk({ title: t('Delete'), text: t('The plugin, its settings and its instances are deleted.'), run: async () => { await bulk('delete'); location.hash = BASE } })}>{t('Delete')}</button>
        </div>
      </div>
      <Notice err={err} />
      <PluginError error={p.error} where={`The plugin "${p.id}" (version ${p.version})`} />
      <div className="plug-layout">
        <section>
          <h2>{t('Instances (%d)', p.instance_list.length)}</h2>
          <p className="muted">{t('A plugin runs when it is enabled and has an enabled instance. Each instance has its own settings.')}</p>
          {p.instance_list.map((i) => (
            <article className="plug-card" key={i.id}>
              <header>
                <h3>{i.name}</h3>
                <span className={'badge ' + (i.enabled ? 'open' : 'closed')}>{i.enabled ? t('Enabled') : t('Disabled')}</span>
                <div className="plug-acts">
                  <button type="button" className="btn" onClick={() => setEdit(i)}>{t('Settings')}</button>
                  <button type="button" className="btn" onClick={() => act(() => api('PATCH', `/plugins/${p.id}/instances/${i.id}`, { enabled: !i.enabled }))}>{i.enabled ? t('Disable') : t('Enable')}</button>
                  <button type="button" className="btn danger" onClick={() => setAsk({ title: t('Delete'), text: t('Delete the instance %s?', i.name), run: () => api('DELETE', `/plugins/${p.id}/instances/${i.id}`) })}>{t('Delete')}</button>
                </div>
              </header>
              {!!p.settings.length && <dl className="plug-values">
                {p.settings.map((s) => <div key={s.key}><dt>{s.label}</dt><dd>{shown(s, i.settings[s.key])}</dd></div>)}
              </dl>}
            </article>))}
          {!p.instance_list.length && <p className="plug-card muted">{t('No instances yet')}</p>}
          <button type="button" className="btn" onClick={() => setEdit('new')}>＋ {t('Add New Instance')}</button>
        </section>
        <aside className="plug-card plug-about">
          <p>{p.description}</p>
          <dl>
            <dt>{t('Version')}</dt><dd>{p.version}</dd>
            {p.author && <><dt>{t('Author')}</dt><dd>{p.author}</dd></>}
          </dl>
          <Reacts list={p.reacts_to} />
        </aside>
      </div>
      {edit && <InstanceForm plugin={p} instance={edit === 'new' ? null : edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload() }} />}
      {upload && <Dialog title={t('Upload new version')} onClose={() => { setUpload(false); reload() }}><Upload /></Dialog>}
      {ask && <Confirm title={ask.title} text={ask.text} onClose={() => setAsk(null)} onYes={() => act(ask.run)} />}
    </div>
  )
}

function InstanceForm({ plugin, instance, onClose, onSaved }: { plugin: Detail; instance: Instance | null; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(instance?.name ?? (plugin.instance_list.length ? '' : plugin.name))
  const [enabled, setEnabled] = useState(instance?.enabled ?? true)
  const [values, setValues] = useState<Record<string, unknown>>(() => Object.fromEntries(plugin.settings.map((s) => [s.key,
    s.type === 'secret' ? '' : instance?.settings[s.key] ?? s.default ?? (s.type === 'bool' ? false : '')])))
  const [fe, setFe] = useState<Record<string, string[]>>({})
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  async function save(e: FormEvent) {
    e.preventDefault()
    setBusy(true); setErr(''); setFe({})
    const settings = Object.fromEntries(plugin.settings.map((s) => [s.key, s.type === 'bool' ? !!values[s.key] : String(values[s.key] ?? '')]))
    try {
      await api(instance ? 'PATCH' : 'POST', `/plugins/${plugin.id}/instances${instance ? '/' + instance.id : ''}`, { name, enabled, settings })
      onSaved()
    } catch (x) {
      const fields = (x as { errors?: Record<string, string[]> }).errors ?? {}
      setFe(fields)
      if (!Object.keys(fields).length) setErr((x as Error).message)
      setBusy(false)
    }
  }
  const fieldError = (k: string) => fe[k] && <small className="error" role="alert">{t(fe[k][0])}</small>
  const set = (k: string, v: unknown) => setValues((c) => ({ ...c, [k]: v }))
  return (
    <Dialog title={instance ? instance.name : t('Add New Instance')} onClose={onClose}>
      <form onSubmit={save} className="plug-form">
        <Notice err={err} />
        <label className="dfield"><span>{t('Name')}</span><input value={name} maxLength={100} onChange={(e) => setName(e.target.value)} />{fieldError('name')}</label>
        <label className="check"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> {t('Enabled')}</label>
        {[...plugin.settings].sort((a, b) => Number(a.type === 'bool') - Number(b.type === 'bool')).map((s) => {
          const key = 'settings.' + s.key, stored = !!(instance?.settings[s.key] as { set?: boolean } | undefined)?.set
          if (s.type === 'bool') return <label className="check" key={s.key}><input type="checkbox" checked={!!values[s.key]} onChange={(e) => set(s.key, e.target.checked)} /> {s.label}{s.hint && <small className="muted"> {s.hint}</small>}{fieldError(key)}</label>
          return (
            <label className="dfield" key={s.key}><span>{s.label}{s.required ? ' *' : ''}</span>
              {s.type === 'textarea' ? <textarea rows={4} value={String(values[s.key] ?? '')} onChange={(e) => set(s.key, e.target.value)} />
                : s.type === 'choice' ? <select value={String(values[s.key] ?? '')} onChange={(e) => set(s.key, e.target.value)}><option value="">—</option>{Object.entries(s.choices ?? {}).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                  : <input type={s.type === 'secret' ? 'password' : s.type === 'number' ? 'number' : 'text'} autoComplete={s.type === 'secret' ? 'new-password' : 'off'} value={String(values[s.key] ?? '')}
                      placeholder={stored ? t('Stored. Leave blank to keep it.') : ''} onChange={(e) => set(s.key, e.target.value)} />}
              {s.hint && <small className="muted">{s.hint}</small>}
              {fieldError(key)}
            </label>)
        })}
        <div className="dfoot"><button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button><button type="submit" className="send" disabled={busy}>{busy ? t('Working…') : t('Save')}</button></div>
      </form>
    </Dialog>
  )
}
