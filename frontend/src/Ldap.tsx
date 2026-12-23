import { useState, type FormEvent } from 'react'
import { Loading, Notice, useLoad } from './Admin'
import { django } from './django'
import { t } from './i18n'

/* Admin > Settings > LDAP: the directories agents sign in against and users are imported from. */

type Directory = {
  id: number; name: string; enabled: boolean; servers: string; domain: string; tls: boolean; verify_cert: boolean
  search_base: string; bind_dn: string; has_password: boolean; schema: string; agent_sign_in: boolean
}
type Step = { ok: boolean; text: string }
type Failure = Error & { errors?: Record<string, string[]> }

const EMPTY: Directory = { id: 0, name: '', enabled: true, servers: '', domain: '', tls: false, verify_cert: true, search_base: '', bind_dn: '', has_password: false, schema: 'auto', agent_sign_in: true }

async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await django<T>(method, path, body)
  if (r === undefined) { location.href = '/scp/login.php'; throw new Error(t('Session expired')) }
  return r
}

export default function Ldap() {
  const { data, error, reload } = useLoad(() => api<{ directories: Directory[]; agents: number }>('GET', '/ldap'), [])
  const [adding, setAdding] = useState(false)
  const [note, setNote] = useState('')
  if (!data) return <Loading error={error} />
  const list = data.directories
  const done = (message: string) => { setNote(message); setAdding(false); reload() }
  return (
    <div className="users admin">
      <div className="usershead"><h1>{t('LDAP')}</h1>
        {!adding && !!list.length && <div className="headact"><button type="button" className="send" onClick={() => { setNote(''); setAdding(true) }}>＋ {t('Add a directory')}</button></div>}
      </div>
      <p className="muted">{t('Agents whose authentication backend is LDAP sign in with their directory password, and users can be imported from the directory. An agent must already exist here.')} {t('Agents using LDAP: %d', data.agents)}</p>
      <Notice note={note} />
      {list.map((d) => <Card key={JSON.stringify(d)} directory={d} agents={data.agents} onDone={done} />)}
      {(adding || !list.length) && <Card directory={EMPTY} agents={data.agents} onDone={done} onCancel={list.length ? () => setAdding(false) : undefined} />}
    </div>
  )
}

function Card({ directory, agents, onDone, onCancel }: { directory: Directory; agents: number; onDone: (message: string) => void; onCancel?: () => void }) {
  const [v, setV] = useState({ ...directory, bind_pw: '' })
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [steps, setSteps] = useState<Step[] | null>(null)
  const [who, setWho] = useState({ username: '', password: '' })
  const set = <K extends keyof typeof v>(k: K, value: (typeof v)[K]) => { setV((old) => ({ ...old, [k]: value })); setSteps(null) }
  const settings = () => ({ name: v.name, enabled: v.enabled, servers: v.servers, domain: v.domain, tls: v.tls, verify_cert: v.verify_cert, search_base: v.search_base, bind_dn: v.bind_dn, bind_pw: v.bind_pw, schema: v.schema, agent_sign_in: v.agent_sign_in })
  async function run(work: () => Promise<void>) {
    setErrors({}); setErr(''); setBusy(true)
    try { await work() } catch (e) {
      const failed = e as Failure
      setErrors(failed.errors ?? {})
      setErr(failed.message)
    }
    setBusy(false)
  }
  const save = (e: FormEvent) => {
    e.preventDefault()
    void run(async () => {
      await api(v.id ? 'PUT' : 'POST', v.id ? `/ldap/${v.id}` : '/ldap', settings())
      set('bind_pw', '')
      onDone(t('Saved'))
    })
  }
  const test = () => void run(async () => {
    setSteps(null)
    setSteps((await api<{ steps: Step[] }>('POST', '/ldap/test', { ...settings(), id: v.id || null, ...who })).steps)
  })
  const remove = () => {
    if (!confirm(agents ? t('Delete this directory? Agents who use LDAP can then sign in only through another directory.') : t('Delete this directory?'))) return
    void run(async () => { await api('DELETE', `/ldap/${v.id}`); onDone(t('Deleted')) })
  }
  const text = (k: 'name' | 'servers' | 'domain' | 'search_base' | 'bind_dn', label: string, hint?: string) => (
    <label className="dfield"><span>{label}</span>
      <input type="text" value={v[k]} onChange={(e) => set(k, e.target.value)} autoComplete="off" spellCheck={false} />
      {hint && <span>{hint}</span>}
      {errors[k] && <small className="error" role="alert">{errors[k][0]}</small>}
    </label>
  )
  const check = (k: 'enabled' | 'tls' | 'verify_cert' | 'agent_sign_in', label: string) => (
    <label className="dcheck"><input type="checkbox" checked={v[k]} onChange={(e) => set(k, e.target.checked)} />{label}</label>
  )
  return (
    <form className="issue-card" onSubmit={save} style={{ maxWidth: 640 }}>
      <h3>{directory.id ? directory.name : t('New directory')}</h3>
      {check('enabled', t('Enabled'))}
      {check('agent_sign_in', t('Agents sign in against this directory'))}
      {text('name', t('Name'))}
      {text('servers', t('Servers'), t('For example ldaps://ldap.example.org. Separate several with spaces.'))}
      {text('domain', t('Domain'), t('For example example.org. Used when no server is given, and for Active Directory sign-in.'))}
      {check('tls', t('Use StartTLS'))}
      {check('verify_cert', t('Check the server’s certificate'))}
      {!v.verify_cert && <div className="state err" role="status">{t('Without this check anyone between this server and the directory can read the passwords.')}</div>}
      <label className="dfield"><span>{t('Type of directory')}</span>
        <select value={v.schema} onChange={(e) => set('schema', e.target.value)}>
          <option value="auto">{t('Detect automatically')}</option>
          <option value="msad">Microsoft Active Directory</option>
          <option value="2307">{t('OpenLDAP and similar (inetOrgPerson)')}</option>
        </select>
      </label>
      {text('search_base', t('Search base'), t('For example ou=people,dc=example,dc=org. Left empty, it follows the domain.'))}
      {text('bind_dn', t('Search account'), t('The account that looks people up. Leave empty if the directory allows anonymous search.'))}
      <label className="dfield"><span>{t('Search account password')}</span>
        <input type="password" value={v.bind_pw} onChange={(e) => set('bind_pw', e.target.value)} autoComplete="new-password" />
        {directory.has_password && <span>{t('Leave empty to keep the stored password.')}</span>}
        {errors.bind_pw && <small className="error" role="alert">{errors.bind_pw[0]}</small>}
      </label>
      <fieldset className="dfield">
        <legend>{t('Test')}</legend>
        <p className="muted">{t('Tries the settings above without saving them. Fill in a user to try their sign-in too.')}</p>
        <label className="dfield"><span>{t('Username')}</span><input type="text" value={who.username} onChange={(e) => setWho({ ...who, username: e.target.value })} autoComplete="off" /></label>
        <label className="dfield"><span>{t('Password')}</span><input type="password" value={who.password} onChange={(e) => setWho({ ...who, password: e.target.value })} autoComplete="new-password" /></label>
        <button type="button" className="btn" onClick={test} disabled={busy}>{busy ? t('Working…') : t('Test connection')}</button>
        {steps && <ul role="status">{steps.map((s, n) => <li key={n}><span className={'check-dot ' + (s.ok ? 'ok' : 'fail')} role="img" aria-label={s.ok ? t('Passed') : t('Failed')} /> {s.text}</li>)}</ul>}
      </fieldset>
      <Notice err={err} />
      <div className="dfoot">
        {!!v.id && <button type="button" className="btn danger" onClick={remove} disabled={busy}>{t('Delete')}</button>}
        {onCancel && <button type="button" className="btn" onClick={onCancel}>{t('Cancel')}</button>}
        <button type="submit" className="send" disabled={busy}>{t('Save')}</button>
      </div>
    </form>
  )
}
