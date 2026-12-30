import { useEffect, useRef, useState, type FormEvent } from 'react'
import { t } from './i18n'
import { ApiError, get, go, post, url, here, resetInfo, type FormField, type Group } from './capi'
import { Html } from './Html'
import { useChallenge } from './Challenge'
import { Errors, Field, Link, Raw, Spinner, startValues, useNotify, useSession } from './PortalUi'

// the extra inputs a bot check adds to a form (its answer), sent along with the typed ones
const extras = (form: HTMLFormElement | null, skip: string[]) => {
  const out: Record<string, string> = {}
  if (form) for (const [k, v] of new FormData(form).entries()) if (typeof v === 'string' && !skip.includes(k)) out[k] = v
  return out
}

type LoginInfo = { title: string; body: string; message: string; challenge: string; external: string[]; lookupOnly: boolean }

// ---- ticket look-up: email address and ticket number
export function Lookup() {
  const check = useChallenge('user')
  const sess = useSession()
  const [info, setInfo] = useState<LoginInfo | null>(null)
  const q = here().q
  const [email, setEmail] = useState(q.get('e') ?? '')
  const [number, setNumber] = useState(q.get('t') ?? '')
  const [error, setError] = useState('')
  const [sent, setSent] = useState('')
  const [busy, setBusy] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  useEffect(() => { get<LoginInfo>('logininfo').then(setInfo).catch(() => undefined) }, [])
  if (!info) return <Spinner />
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError(''); setSent('')
    try {
      const r = await post<{ status: string; redirect?: string; message?: string }>('login', { lemail: email, lticket: number, challenge: check.token(), ...extras(form.current, ['lemail', 'lticket']) })
      if (r.status === 'ok' && r.redirect) location.href = r.redirect
      else { check.reset(); setSent(r.message ?? '') }
    } catch (x) { setError(x instanceof ApiError ? x.message : t('Something went wrong')); try { (window as unknown as { stTurnstileReset?: () => void }).stTurnstileReset?.() } catch { /* no bot check */ }
      check.reset() }
    finally { setBusy(false) }
  }
  return (
    <div id="access-page-wrapper">
      <div className="form-header-main">
        <h1>{t('Check Ticket Status')}</h1>
        <p>{t('Please provide your email address and a ticket number.')} {sess.verifyEmail ? t('An access link will be emailed to you.') : t('This will sign you in to view your ticket.')}</p>
      </div>
      <div className="access-card">
        <form id="clientLogin" ref={form} onSubmit={submit}>
          {sent && <div className="login-notice"><strong>{sent}</strong></div>}
          <div className="login-error"><strong>{error}</strong></div>
          <div className="input-group">
            <label htmlFor="email">{t('Email Address')}</label>
            <input id="email" placeholder={t('e.g. john.doe@osticket.com')} type="email" name="lemail" value={email} onChange={(e) => setEmail(e.target.value)} className="nowarn" />
          </div>
          <div className="input-group">
            <label htmlFor="ticketno">{t('Ticket Number')}</label>
            <input id="ticketno" type="text" name="lticket" placeholder={t('e.g. 051243')} value={number} onChange={(e) => setNumber(e.target.value)} className="nowarn" />
          </div>
          {check.widget ?? (info.challenge && <Html html={info.challenge} />)}
          <button type="submit" className="btn-primary" disabled={busy}>{sess.verifyEmail ? t('Email Access Link') : t('View Ticket')}</button>
        </form>
      </div>
    </div>
  )
}

// ---- sign in
export function Login() {
  const check = useChallenge('user')
  const sess = useSession()
  const [info, setInfo] = useState<LoginInfo | null>(null)
  const q = here().q
  const [user, setUser] = useState(q.get('e') ?? '')
  const [pass, setPass] = useState('')
  const [error, setError] = useState('')
  const [sso] = useState(() => new URLSearchParams(location.search).get('sso'))
  const [reset, setReset] = useState(false)
  const [busy, setBusy] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  useEffect(() => { get<LoginInfo>('logininfo').then((x) => { setInfo(x); setError(x.message) }).catch(() => undefined) }, [])
  if (!info) return <Spinner />
  if (info.lookupOnly) return <Lookup />
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError('')
    try {
      const r = await post<{ redirect: string; csrf: string }>('login', { luser: user, lpasswd: pass, challenge: check.token(), ...extras(form.current, ['luser', 'lpasswd']) })
      location.href = r.redirect
    } catch (x) {
      if (x instanceof ApiError) { setError(x.message); setReset(true) } else setError(t('Something went wrong'))
      try { (window as unknown as { stTurnstileReset?: () => void }).stTurnstileReset?.() } catch { /* no bot check */ }
      check.reset()
    } finally { setBusy(false) }
  }
  return (
    <div id="login-page-wrapper">
      <div className="form-header-main"><h1><Raw html={info.title} /></h1><Raw html={info.body} /></div>
      <div className="auth-card">
        <form id="clientLogin" ref={form} onSubmit={submit}>
          {(error || sso === 'denied' || sso === 'error') && <div className="error-banner" role="alert">{error || (sso === 'denied' ? t('That account cannot sign in here. Contact the help desk.') : t('Single sign-on failed. Try again.'))}</div>}
          <div className="input-group">
            <label htmlFor="username">{t('Email or Username')}</label>
            <input id="username" placeholder="name@example.com" type="text" name="luser" value={user} onChange={(e) => setUser(e.target.value)} className="nowarn" autoComplete="username" />
          </div>
          <div className="input-group">
            <label htmlFor="passwd">{t('Password')}</label>
            <input id="passwd" placeholder={t('Enter password')} type="password" name="lpasswd" maxLength={128} value={pass} onChange={(e) => setPass(e.target.value)} className="nowarn" autoComplete="current-password" />
          </div>
          {check.widget ?? (info.challenge && <Html html={info.challenge} />)}
          <button type="submit" className="btn-primary" disabled={busy}>{t('Sign In')}</button>
        </form>
        {info.external.length > 0 && (
          <>
            <div className="auth-divider"><span>{t('or')}</span></div>
            {info.external.map((h, i) => <Html key={i} className="external-auth" html={h} />)}
          </>
        )}
      </div>
      <div className="auth-footer-links">
        {reset && sess.allowReset && <Link to="pwreset.php" className="link-muted">{t('Forgot Password?')}</Link>}
        {sess.registrationOpen && <Link to="account.php?do=create">{t("Don't have an account? Sign up")}</Link>}
        <a href={url('scp/')}>{t('Are you an Agent?')}</a>
      </div>
    </div>
  )
}

// ---- time zone and the form fields shared by registration and profile
function Zone({ zones, value, onChange }: { zones: string[]; value: string; onChange: (v: string) => void }) {
  // a visitor without a saved zone starts with the one the browser reports
  useEffect(() => { if (!value) { try { onChange(Intl.DateTimeFormat().resolvedOptions().timeZone) } catch { /* unknown */ } } }, [value, onChange])
  return (
    <div className="input-group timezone-group">
      <label htmlFor="timezone-dropdown">{t('Time Zone')}</label>
      <select id="timezone-dropdown" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">— {t('Select')} —</option>
        {zones.map((z) => <option key={z} value={z}>{z}</option>)}
      </select>
    </div>
  )
}

// ---- registration
type Reg = { registered?: boolean; fields: FormField[]; zones: string[]; import: null | { token: string; backend: string } }
export function Register() {
  const sess = useSession()
  const q = here().q
  const [d, setD] = useState<Reg | null>(null)
  const [vals, setVals] = useState<Record<string, string | boolean | string[]>>({})
  const [zone, setZone] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<{ title: string; html: string } | null>(null)
  const [thanks, setThanks] = useState<{ title: string; html: string } | null>(null)
  const confirmed = q.has('confirmed')
  const check = useChallenge('register')
  useEffect(() => {
    if (confirmed) { get<{ title: string; html: string }>('accountconfirmed').then(setThanks).catch(() => go(url('index.php'), true)); return }
    get<Reg>('register').then((x) => {
      if (x.registered) { go(url('profile.php'), true); return }
      setD(x); setVals(startValues(x.fields))
    }).catch((e) => setMessage(e.message))
  }, [confirmed])
  if (confirmed)
    return thanks ? <div id="register-page-wrapper"><div className="register-card">{thanks.html ? <Raw className="thread-body" html={thanks.html} /> : <h1>{t('Account Registration')}</h1>}<p><Link to="tickets.php" className="btn-primary">{t('Tickets')}</Link></p></div></div> : <Spinner />
  if (message && !d) return <div className="msg-page"><p>{message}</p></div>
  if (!d) return <Spinner />
  if (done)
    return <div id="register-page-wrapper"><div className="register-card"><h1>{done.title}</h1><Raw className="thread-body" html={done.html} /></div></div>
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErrors({}); setMessage('')
    try {
      const body = { challenge: check.token(), do: d.import ? 'import' : 'create', import_token: d.import?.token, timezone: zone, fields: { ...vals, ...Object.fromEntries(d.fields.filter((f) => ['email', 'name', 'phone'].includes(f.name)).map((f) => [f.name, vals[f.id]])) } }
      const r = await post<{ ok?: boolean; redirect?: string; title: string; html: string }>('register', body)
      if (r.redirect) { location.href = r.redirect; return }
      setDone({ title: r.title, html: r.html })
    } catch (x) {
      check.reset()
      if (x instanceof ApiError) { setErrors(x.errors); setMessage(x.message) } else setMessage(t('Something went wrong'))
    } finally { setBusy(false) }
  }
  return (
    <div id="register-page-wrapper">
      <div className="form-header-main">
        <h1>{t('Account Registration')}</h1>
        <p>{t('Use the forms below to create or update the information we have on file for your account')}</p>
      </div>
      <div className="register-card">
        <form onSubmit={submit}>
          <Errors errors={{}} message={message} />
          <div className="form-section">
            {d.fields.map((f) => <Field key={f.id} f={{ ...f, locked: f.locked }} value={vals[f.id]} error={errors[f.id] || errors[f.name]} onChange={(v) => setVals({ ...vals, [f.id]: v })} />)}
          </div>
          <div className="form-section">
            <hr /><h3>{t('Preferences')}</h3>
            <Zone zones={d.zones} value={zone} onChange={setZone} />
          </div>
          <div className="form-section">
            <hr /><h3>{t('Access Credentials')}</h3>
            {d.import
              ? <div className="input-group"><label>{t('Login With')}:</label><div style={{ padding: '12px 15px', background: '#f7fafc', borderRadius: 6 }}>{d.import.backend}</div></div>
              : <div className="input-group">{t('Confirm your email address to set your password.')}</div>}
          </div>
          {check.widget}
          <div className="button-group">
            <button type="submit" className="btn-primary" disabled={busy}>{t('Register')}</button>
            <button type="button" className="btn-secondary" onClick={() => go(url('index.php'))}>{t('Cancel')}</button>
          </div>
        </form>
        {sess.user && null}
      </div>
    </div>
  )
}

// ---- the profile
type Prof = { groups: Group[]; zones: string[]; timezone: string; lang: string; langs: { code: string; name: string }[]; canPassword: boolean; needsCurrent: boolean; canChangeEmail: boolean; pendingEmail: string }
export function Profile({ forced }: { forced?: boolean }) {
  const sess = useSession()
  const notify = useNotify()
  const [d, setD] = useState<Prof | null>(null)
  const [vals, setVals] = useState<Record<string, string | boolean | string[]>>({})
  const [zone, setZone] = useState('')
  const [lang, setLang] = useState('')
  const [pw, setPw] = useState({ cpasswd: '', passwd1: '', passwd2: '' })
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    get<Prof>('profile').then((x) => { setD(x); setZone(x.timezone); setLang(x.lang); setVals(startValues(x.groups.flatMap((g) => g.fields))) })
      .catch((e) => { if (e instanceof ApiError && e.status === 401) location.href = url('login.php'); else if (e instanceof ApiError && e.status === 403) go(url('tickets.php'), true); else setMessage(e.message) })
  }, [])
  if (message && !d) return <div className="msg-page"><p>{message}</p></div>
  if (!d) return <Spinner />
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErrors({}); setMessage('')
    try {
      const named = Object.fromEntries(d.groups.flatMap((g) => g.fields).filter((f) => ['email', 'name', 'phone'].includes(f.name)).map((f) => [f.name, vals[f.id]]))
      await post('profile', { fields: { ...vals, ...named }, timezone: zone, lang, ...pw })
      notify('ok', t('Profile updated'))
      location.href = url('tickets.php')
    } catch (x) {
      if (x instanceof ApiError) { setErrors(x.errors); setMessage(x.message) } else setMessage(t('Something went wrong'))
    } finally { setBusy(false) }
  }
  return (
    <div className="profile-page">
      <div className="profile-header">
        <h1>{t('Manage Your Profile Information')}</h1>
        <p>{t('Use the forms below to update the information we have on file for your account')}</p>
      </div>
      {(forced || sess.user?.mustChangePassword) && <div className="warning-banner">{t('Password change required to continue')}</div>}
      <form onSubmit={submit} className="profile-form">
        <Errors errors={{}} message={message} />
        <div className="profile-card form-card">
          <div className="profile-card-head"><div><div className="profile-card-title">{t('Account Details')}</div><div className="profile-card-hint">{t('Update your contact information.')}</div></div></div>
          <div className="profile-card-body form-section">
            {d.groups.map((g) => g.fields.map((f) => <Field key={f.id} f={f} value={vals[f.id]} error={errors[f.id] || errors[f.name]} onChange={(v) => setVals({ ...vals, [f.id]: v })} />))}
          </div>
        </div>
        <div className="profile-card form-card">
          <div className="profile-card-head"><div className="profile-card-title">{t('Preferences')}</div><div className="profile-card-hint">{t('Time zone and language for notifications and display.')}</div></div>
          <div className="profile-card-body form-section">
            <Zone zones={d.zones} value={zone} onChange={setZone} />
            {errors.timezone && <div className="error-text">{errors.timezone}</div>}
            {d.langs.length > 0 && (
              <div className="input-group">
                <label htmlFor="lang-select">{t('Preferred Language')}</label>
                <select id="lang-select" value={lang} onChange={(e) => setLang(e.target.value)}>
                  <option value="">— {t('Use Browser Preference')} —</option>
                  {d.langs.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
                </select>
              </div>
            )}
          </div>
        </div>
        {d.canPassword && (
          <div className="profile-card form-card">
            <div className="profile-card-head"><div className="profile-card-title">{t('Access Credentials')}</div><div className="profile-card-hint">{t('Change your password to keep your account secure.')}</div></div>
            <div className="profile-card-body form-section">
              {d.needsCurrent && <div className="input-group"><label htmlFor="cpasswd">{t('Current Password')}</label><input id="cpasswd" type="password" maxLength={128} value={pw.cpasswd} autoComplete="current-password" onChange={(e) => setPw({ ...pw, cpasswd: e.target.value })} /><div className="error-text">{errors.cpasswd}</div></div>}
              <div className="input-group"><label htmlFor="passwd1">{t('New Password')}</label><input id="passwd1" type="password" maxLength={128} value={pw.passwd1} autoComplete="new-password" onChange={(e) => setPw({ ...pw, passwd1: e.target.value })} /><div className="error-text">{errors.passwd1}</div></div>
              <div className="input-group"><label htmlFor="passwd2">{t('Confirm New Password')}</label><input id="passwd2" type="password" maxLength={128} value={pw.passwd2} autoComplete="new-password" onChange={(e) => setPw({ ...pw, passwd2: e.target.value })} /><div className="error-text">{errors.passwd2}</div></div>
            </div>
          </div>
        )}
        <div className="profile-actions">
          <button type="submit" className="btn-primary" disabled={busy}>{t('Update')}</button>
          <button type="button" className="btn-ghost" onClick={() => go(url('index.php'))}>{t('Cancel')}</button>
        </div>
      </form>
      {d.pendingEmail && <p>{t('Pending email change to')} <strong>{d.pendingEmail}</strong>. {t('Check that inbox for the confirmation link. Your current email remains active until confirmation.')}</p>}
      {d.canChangeEmail && <p className="profile-extra"><Link to="email-change.php" className="btn-secondary">{t('Change email address')}</Link></p>}
    </div>
  )
}

// ---- a new email address: asked for while signed in, confirmed from the link in the mail
export function EmailChange() {
  const sess = useSession()
  const q = here().q
  const user = q.get('user'); const token = q.get('token')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [state, setState] = useState<'' | 'done' | 'requested'>('')
  const run = async (e: FormEvent, body: Record<string, unknown>, next: 'done' | 'requested') => {
    e.preventDefault(); setErrors({}); setMessage('')
    try { await post('emailchange', body); setState(next) } catch (x) { if (x instanceof ApiError) { setErrors(x.errors); setMessage(x.message) } }
  }
  return (
    <div className="emailchange">
      <h1>{t('Change Email Address')}</h1>
      {state === 'done' && <p>{t('Your email address has been changed.')}</p>}
      {state === 'requested' && <p>{t('Check the new address for a confirmation link. Your current address remains active until you confirm it.')}</p>}
      {!state && user && token && (
        <form onSubmit={(e) => run(e, { do: 'confirm', user, token }, 'done')}>
          {message && <div className="error-banner" role="alert">{message}</div>}
          <button type="submit" className="btn-primary">{t('Confirm Email Address')}</button>
        </form>
      )}
      {!state && !(user && token) && sess.user && !sess.user.guest && (
        <form onSubmit={(e) => run(e, { do: 'request', email, password }, 'requested')}>
          <p>{t('Your current email remains active until the new address is confirmed.')}</p>
          <label>{t('New Email Address')}<input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>{errors.email && <div className="error">{errors.email}</div>}
          <label>{t('Current Password')}<input type="password" required value={password} autoComplete="current-password" onChange={(e) => setPassword(e.target.value)} /></label>{errors.password && <div className="error">{errors.password}</div>}
          {message && <div className="error-banner" role="alert">{message}</div>}
          <button type="submit" className="btn-primary">{t('Send Confirmation')}</button>
        </form>
      )}
      {!state && !(user && token) && !(sess.user && !sess.user.guest) && <p>{t('Sign in to request an email change.')}</p>}
    </div>
  )
}

// ---- forgotten password: ask for the mail, then (from the link) sign in again to set a new one
export function PwReset() {
  const q = here().q
  const token = q.get('token')
  const [userid, setUserid] = useState('')
  const [sent, setSent] = useState(false)
  const [message, setMessage] = useState(token ? t('Re-enter your username or email') : t('Enter your username or email address below'))
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [needsPassword, setNeedsPassword] = useState(false)
  const check = useChallenge('reset')
  useEffect(() => { if (token) resetInfo(token).then((x) => setNeedsPassword(x.needsPassword)).catch((e) => setError(e instanceof ApiError ? e.message : '')) }, [token])
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setError('')
    if (needsPassword && password !== again) { setError(t('Passwords do not match')); return }
    setBusy(true)
    try {
      if (token) {
        const r = await post<{ redirect: string }>('pwreset', { userid, token, ...(needsPassword ? { password } : {}) })
        location.href = r.redirect
      } else {
        await post('pwsend', { userid, challenge: check.token() })
        setSent(true)
      }
    } catch (x) { setError(x instanceof ApiError ? x.message : t('Something went wrong')); setMessage(''); check.reset() } finally { setBusy(false) }
  }
  if (sent) {
    return (
      <div id="login-page-wrapper"><div className="form-header-main"><h1>{t('Forgot My Password')}</h1></div>
        <div className="auth-card"><p>{t('If the information provided is valid a password reset email will be sent to the email address you have on file. If you do not receive the email or have trouble reseting your password, please contact support.')}</p></div></div>
    )
  }
  return (
    <div id="login-page-wrapper">
      <div className="form-header-main">
        <h1>{t('Forgot My Password')}</h1>
        <Raw html={token ? t('Enter your username or email address again in the form below and press the <strong>Login</strong> to access your account and reset your password.') : t('Enter your username or email address in the form below and press the <strong>Send Email</strong> button to have a password reset link sent to your email account on file.')} />
      </div>
      <div className="auth-card">
        <form id="clientLogin" onSubmit={submit}>
          {(error || message) && <div className={error ? 'error-banner' : ''}><strong>{error || message}</strong></div>}
          <div className="input-group">
            <label htmlFor="username">{t('Username')}</label>
            <input id="username" type="text" name="userid" value={userid} onChange={(e) => setUserid(e.target.value)} autoComplete="username" />
          </div>
          {needsPassword && (
            <>
              <div className="input-group"><label htmlFor="passwd1">{t('New Password')}</label><input id="passwd1" type="password" maxLength={128} value={password} autoComplete="new-password" onChange={(e) => setPassword(e.target.value)} /></div>
              <div className="input-group"><label htmlFor="passwd2">{t('Confirm New Password')}</label><input id="passwd2" type="password" maxLength={128} value={again} autoComplete="new-password" onChange={(e) => setAgain(e.target.value)} /></div>
            </>)}
          {!token && check.widget}
          <button type="submit" className="btn-primary" disabled={busy}>{token ? t('Login') : t('Send Email')}</button>
        </form>
      </div>
    </div>
  )
}
