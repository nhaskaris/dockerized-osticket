import { useState, type FormEvent } from 'react'
import { Loading, Notice, useLoad } from './Admin'
import { django } from './django'
import { t } from './i18n'

/* Admin > Settings > Single sign-on: the OAuth2 / OpenID Connect providers, e.g. Keycloak. */

type Provider = {
  id: number; name: string; enabled: boolean; audience: string; clientId: string; has_secret: boolean
  urlAuthorize: string; urlAccessToken: string; urlResourceOwnerDetails: string; scopes: string
  attr_username: string; attr_email: string; attr_givenname: string; attr_surname: string; verify_email: boolean
  callbacks?: { agents: string; users: string }
}
type Failure = Error & { errors?: Record<string, string[]> }
type Text = 'name' | 'clientId' | 'urlAuthorize' | 'urlAccessToken' | 'urlResourceOwnerDetails' | 'scopes' | 'attr_username' | 'attr_email' | 'attr_givenname' | 'attr_surname'

const EMPTY: Provider = { id: 0, name: '', enabled: true, audience: 'all', clientId: '', has_secret: false, urlAuthorize: '', urlAccessToken: '', urlResourceOwnerDetails: '', scopes: 'openid profile email', attr_username: 'email', attr_email: 'email', attr_givenname: 'given_name', attr_surname: 'family_name', verify_email: true }

async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await django<T>(method, path, body)
  if (r === undefined) { location.href = '/scp/login.php'; throw new Error(t('Session expired')) }
  return r
}

export default function SignOn() {
  const { data, error, reload } = useLoad(() => api<{ providers: Provider[] }>('GET', '/sign-on'), [])
  const [adding, setAdding] = useState(false)
  const [note, setNote] = useState('')
  if (!data) return <Loading error={error} />
  const list = data.providers
  const done = (message: string) => { setNote(message); setAdding(false); reload() }
  return (
    <div className="users admin">
      <div className="usershead"><h1>{t('Single sign-on')}</h1>
        {!adding && !!list.length && <div className="headact"><button type="button" className="send" onClick={() => { setNote(''); setAdding(true) }}>＋ {t('Add a provider')}</button></div>}
      </div>
      <p className="muted">{t('Sign in through an OAuth2 or OpenID Connect provider such as Keycloak.')}</p>
      <Notice note={note} />
      {list.map((p) => <Card key={JSON.stringify(p)} provider={p} onDone={done} />)}
      {(adding || !list.length) && <Card provider={EMPTY} onDone={done} onCancel={list.length ? () => setAdding(false) : undefined} />}
    </div>
  )
}

function Card({ provider, onDone, onCancel }: { provider: Provider; onDone: (message: string) => void; onCancel?: () => void }) {
  const [v, setV] = useState({ ...provider, clientSecret: '' })
  const [errors, setErrors] = useState<Record<string, string[]>>({})
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const set = <K extends keyof typeof v>(k: K, value: (typeof v)[K]) => setV((old) => ({ ...old, [k]: value }))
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
      await api(v.id ? 'PUT' : 'POST', v.id ? `/sign-on/${v.id}` : '/sign-on', v)
      onDone(t('Saved'))
    })
  }
  const remove = () => {
    if (!confirm(t('Delete this sign-in provider?'))) return
    void run(async () => { await api('DELETE', `/sign-on/${v.id}`); onDone(t('Deleted')) })
  }
  const text = (k: Text, label: string, hint?: string) => (
    <label className="dfield"><span>{label}</span>
      <input type="text" value={v[k]} onChange={(e) => set(k, e.target.value)} autoComplete="off" spellCheck={false} />
      {hint && <span>{hint}</span>}
      {errors[k] && <small className="error" role="alert">{errors[k][0]}</small>}
    </label>
  )
  return (
    <form className="issue-card" onSubmit={save} style={{ maxWidth: 640 }}>
      <h3>{provider.id ? provider.name : t('New provider')}</h3>
      <label className="dcheck"><input type="checkbox" checked={v.enabled} onChange={(e) => set('enabled', e.target.checked)} />{t('Enabled')}</label>
      {text('name', t('Name'), t('Shown on the sign-in button.'))}
      <label className="dfield"><span>{t('Who signs in with it')}</span>
        <select value={v.audience} onChange={(e) => set('audience', e.target.value)}>
          <option value="all">{t('Agents and users')}</option>
          <option value="agents">{t('Agents only')}</option>
          <option value="users">{t('Users only')}</option>
        </select>
      </label>
      <label className="dcheck"><input type="checkbox" checked={v.verify_email} onChange={(e) => set('verify_email', e.target.checked)} />{t('Refuse users whose email the provider has not verified')}</label>
      {!v.verify_email && <div className="state err" role="status">{t('Without this check anyone who can set an email address at the provider can sign in as that user.')}</div>}
      {provider.callbacks && <div className="dfield"><span>{t('Addresses the provider must allow')}</span>
        <code style={{ overflowWrap: 'anywhere' }}>{provider.callbacks.agents}</code><code style={{ overflowWrap: 'anywhere' }}>{provider.callbacks.users}</code></div>}
      {text('clientId', t('Client ID'))}
      <label className="dfield"><span>{t('Client secret')}</span>
        <input type="password" value={v.clientSecret} onChange={(e) => set('clientSecret', e.target.value)} autoComplete="new-password" />
        {provider.has_secret && <span>{t('Leave empty to keep the stored secret.')}</span>}
        {errors.clientSecret && <small className="error" role="alert">{errors.clientSecret[0]}</small>}
      </label>
      {text('urlAuthorize', t('Authorization address'))}
      {text('urlAccessToken', t('Token address'))}
      {text('urlResourceOwnerDetails', t('User information address'))}
      {text('scopes', t('Scopes'))}
      {text('attr_username', t('Username attribute'))}
      {text('attr_email', t('Email attribute'))}
      {text('attr_givenname', t('First name attribute'))}
      {text('attr_surname', t('Last name attribute'))}
      <Notice err={err} />
      <div className="dfoot">
        {!!v.id && <button type="button" className="btn danger" onClick={remove} disabled={busy}>{t('Delete')}</button>}
        {onCancel && <button type="button" className="btn" onClick={onCancel}>{t('Cancel')}</button>}
        <button type="submit" className="send" disabled={busy}>{t('Save')}</button>
      </div>
    </form>
  )
}
