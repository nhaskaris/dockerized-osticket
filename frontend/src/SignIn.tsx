import { useChallenge } from './Challenge'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { t } from './i18n'
import { Html } from './Html'
import { djangoCode, djangoProviders, djangoResetMail, djangoResetPassword, djangoScreen, djangoSignIn, djangoSignOut, enter, enabled as apiEnabled, type SsoProvider } from './django'
import Gate from './TwoFactorSetup'

/* The sign-in and password reset screens. They work with the Django backend alone; while the classic panel is there too,
   signin-api.php gives the agent its session as well. */
type Config = {
  message: string; banner: string; csrf: string; allowReset: boolean; company: string; logo: string; home: string
  signedIn: boolean; dest: string; twofa: { fields: { name: string; label: string; hint: string }[] } | null
  challenge: string; external: string[]
}
type Reply = { status?: string; redirect?: string; message?: string; showReset?: boolean; reload?: boolean }
const API = '/scp/signin-api.php'

// The agent signs in to the Django backend first (it serves the ported routes and asks for the second factor) and then, with
// the same password, to PHP. Without a Django session (LDAP/SSO, backend down) PHP alone signs in and the screens use the PHP
// routes. If Django asks for a code it is asked here before PHP is touched.
async function call(route: string, csrf?: string, form?: HTMLFormElement | Record<string, string>): Promise<{ code: number; body: Reply & Partial<Config> }> {
  const init: RequestInit = { credentials: 'same-origin', headers: { Accept: 'application/json' }, cache: 'no-store' }
  if (form) {
    const data = form instanceof HTMLFormElement ? new URLSearchParams(new FormData(form) as unknown as Record<string, string>) : new URLSearchParams(form)
    init.method = 'POST'
    init.body = data
    init.headers = { ...init.headers, 'X-CSRFToken': csrf ?? '', 'Content-Type': 'application/x-www-form-urlencoded' }
  }
  const res = await fetch(`${API}?r=${route}`, init)
  let body = {}
  try { body = await res.json() } catch { /* not JSON */ }
  return { code: res.status, body }
}

const HOME = '/scp/app/'

const Ico = ({ d }: { d: string }) => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
)
const ICON = {
  user: 'M20 21v-1a5 5 0 00-5-5H9a5 5 0 00-5 5v1M12 11a4 4 0 100-8 4 4 0 000 8z',
  lock: 'M7 11V8a5 5 0 0110 0v3M5 11h14v10H5z',
  mail: 'M3 6h18v12H3zM3 7l9 6 9-6',
  key: 'M15 7a4 4 0 11-3.9 4.9L4 19v-3H1v-3h3l5.1-5.1A4 4 0 0115 7z',
}

// an input with an icon in front; a password also gets a show/hide button
function Field({ icon, reveal, ...p }: React.InputHTMLAttributes<HTMLInputElement> & { icon: keyof typeof ICON; reveal?: boolean }) {
  const [shown, setShown] = useState(false)
  return (
    <div className="signin-field">
      <span className="signin-fi"><Ico d={ICON[icon]} /></span>
      <input {...p} type={reveal && shown ? 'text' : p.type} />
      {reveal && (
        <button type="button" className="signin-eye" onClick={() => setShown(!shown)} aria-label={shown ? t('Hide password') : t('Show password')} aria-pressed={shown}>
          <Ico d={shown ? 'M3 3l18 18M10.6 10.6a2 2 0 002.8 2.8M9.9 5.1A9.8 9.8 0 0112 5c5 0 9 4 10 7-.4 1.2-1.3 2.6-2.6 3.8M6.5 6.6C4.3 8 2.8 10 2 12c1 3 5 7 10 7 1.5 0 2.9-.3 4.1-.9' : 'M2 12c1-3 5-7 10-7s9 4 10 7c-1 3-5 7-10 7S3 15 2 12zM12 15a3 3 0 100-6 3 3 0 000 6z'} />
        </button>
      )}
    </div>
  )
}

const Callout = ({ bad, children }: { bad: boolean; children: React.ReactNode }) => (
  <div className="signin-callout" data-bad={bad || undefined} role={bad ? 'alert' : 'status'}>{children}</div>
)

// Signed in to the Django backend (password, directory or single sign-on, and the second factor): ask the classic panel to
// give the same agent its own session, then go in. `extra` carries the bot-check fields of the password form.
function Finish({ csrf, extra, password }: { csrf: string; extra: Record<string, string>; password: boolean }) {
  const [err, setErr] = useState('')
  const started = useRef(false) // once: a re-render must not post it again
  useEffect(() => {
    if (started.current) return
    started.current = true
    if (!csrf) { enter(HOME); return }
    call('handoff', csrf, { ...extra, ...(password ? { 'password-step': '1' } : {}) })
      .then(({ code, body }) => {
        if (body.status === 'ok' && body.redirect) enter(body.redirect)
        else if (code === 404 || code >= 502) enter(HOME)
        else { void djangoSignOut(); setErr(body.message || t('Invalid login')) }
      })
      .catch(() => { void djangoSignOut(); setErr(t('Something went wrong')) })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return err ? <><Callout bad>{err}</Callout><p className="signin-note"><a href="/scp/login.php">{t('Back to Main')}</a></p></> : <p className="signin-note">{t('Loading…')}</p>
}

// the second factor after a single sign-on (the password sign-in has its own, inside the form)
function SsoCode({ csrf }: { csrf: string }) {
  const [code, setCode] = useState('')
  const [msg, setMsg] = useState(t('Enter the verification code from your two-factor method.'))
  const [bad, setBad] = useState(false)
  const [busy, setBusy] = useState(false)
  const [ok, setOk] = useState(false)
  if (ok) return <Gate><Finish csrf={csrf} extra={{}} password={false} /></Gate>
  return (
    <>
      <Callout bad={bad}>{msg}</Callout>
      <form onSubmit={async (e) => { e.preventDefault(); setBusy(true); if (await djangoCode(code.trim())) setOk(true); else { setMsg(t('Invalid Code')); setBad(true); setCode('') } setBusy(false) }} autoComplete="off">
        <label>{t('Verification Code')}
          <Field icon="key" type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} autoFocus />
        </label>
        <button className="signin-btn" type="submit" disabled={busy || code.length !== 6}>{t('Verify')}</button>
      </form>
    </>
  )
}

function Shell({ cfg, children }: { cfg: Config | null; children: React.ReactNode }) {
  return (
    <div className="signin">
      <main className="signin-box">
        <a className="signin-back" href={cfg?.home ?? '/'} aria-label={t('Back to Main')}>←</a>
        {cfg?.logo && <a href={HOME} className="signin-logo"><img src={cfg.logo} alt={'osTicket :: ' + t('Staff Control Panel')} /></a>}
        {cfg && <h1 className="signin-title">{t('Staff Control Panel')}</h1>}
        {children}
        {cfg && <footer className="signin-foot">{t('Copyright')} © {cfg.company}</footer>}
      </main>
      <p className="signin-powered">{t('Powered by')} <a href="http://www.osticket.com" target="_blank" rel="noreferrer">osTicket</a></p>
    </div>
  )
}

function useConfig() {
  const [cfg, setCfg] = useState<Config | null>(null)
  const [err, setErr] = useState('')
  const load = () => Promise.all([djangoScreen(), call('config').then((r) => (r.code === 200 && r.body.csrf ? (r.body as Config) : null)).catch(() => null)]).then(([dj, php]) => {
    if (php?.signedIn) { enter(php.dest); return }
    if (!dj) { if (php) setCfg(php); else setErr(t('Something went wrong')); return }
    if (dj.signed_in && !php) { enter(HOME); return }
    setCfg({
      message: php?.message || dj.title || t('Authentication Required'), banner: dj.banner, company: dj.company, allowReset: dj.allow_reset,
      logo: dj.logo || php?.logo || '', home: php?.home ?? '/', csrf: php?.csrf ?? '', signedIn: false, dest: php?.dest ?? HOME,
      twofa: php?.twofa ?? null, challenge: php?.challenge ?? '', external: php?.external ?? [],
    })
  })
  useEffect(() => { void load() }, [])
  return { cfg, err, load, setCfg }
}

function Login({ cfg, reload }: { cfg: Config; reload: () => void }) {
  const [msg, setMsg] = useState(cfg.message)
  const [bad, setBad] = useState(false)
  const [reset, setReset] = useState(false)
  const [busy, setBusy] = useState(false)
  const [csrf, setCsrf] = useState(cfg.csrf)
  const [shake, setShake] = useState(false)
  useEffect(() => { setCsrf(cfg.csrf) }, [cfg.csrf])
  const second = !!cfg.twofa
  const [dj, setDj] = useState<Record<string, string> | null>(null) // the form values, while Django waits for its code
  const [done, setDone] = useState<Record<string, string> | null>(null) // signed in to Django: the classic panel follows
  const [sso, setSso] = useState<SsoProvider[]>([])
  useEffect(() => { void djangoProviders().then(setSso) }, [])
  const [djCode, setDjCode] = useState('')
  const check = useChallenge('agent')

  // what PHP answered to the password (or its own code)
  function afterPhp(body: Reply & Partial<Config>, form?: HTMLFormElement | null): boolean {
    if (body.status === 'ok' && body.redirect) { location.href = body.redirect; return true }
    if (body.status === 'twofa' || body.reload) { reload(); return true }
    void djangoSignOut() // PHP said no: no half-signed-in Django session stays behind
    setDj(null); setDjCode('')
    setMsg(body.message || t('Invalid login')); setBad(true); setShake(true)
    if (body.showReset) setReset(true)
    const pw = form?.elements.namedItem('passwd') as HTMLInputElement | null | undefined
    if (pw) { pw.value = ''; pw.focus() }
    // bot-check tokens are single use
    ;(window as unknown as { stTurnstileReset?: () => void }).stTurnstileReset?.()
    return false
  }

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    setBusy(true)
    try {
      const values = Object.fromEntries(new FormData(form) as unknown as Iterable<[string, string]>)
      const fields = { ...values, passwd: '' }
      const via = second ? { error: '' } : await djangoSignIn(values.userid ?? '', values.passwd ?? '', check.token())
      if (via === 'code') {
        setDj(fields); setMsg(t('Enter the verification code from your two-factor method.')); setBad(false); setBusy(false)
        return
      }
      if (via === 'ok') { setDone(fields); return }
      if (!second) check.reset() // a token is good for one try
      if (!csrf) { // no classic panel to try
        setMsg(via.error ? t(via.error) : t('Something went wrong')); setBad(true); setShake(true); setBusy(false)
        const pw = form.elements.namedItem('passwd') as HTMLInputElement
        pw.value = ''; pw.focus(); setReset(true)
        return
      }
      const { body } = await call(second ? 'twofa' : 'login', csrf, form)
      if (afterPhp(body, form)) return
    } catch { setMsg(t('Something went wrong')); setBad(true) }
    setBusy(false)
  }

  async function submitDjCode(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true)
    try {
      if (!(await djangoCode(djCode.trim()))) { setMsg(t('Invalid Code')); setBad(true); setShake(true); setDjCode(''); setBusy(false); return }
      setDone(dj ?? {})
      return
    } catch { setMsg(t('Something went wrong')); setBad(true) }
    setBusy(false)
  }

  if (done) return <Gate><Finish csrf={csrf} extra={done} password /></Gate>
  return (
    <>
      <Callout bad={bad}>{msg}</Callout>
      {cfg.banner && <Html html={cfg.banner} className="signin-banner" />}
      {dj ? (
        <form onSubmit={submitDjCode} autoComplete="off" className={shake ? 'shake' : undefined} onAnimationEnd={() => setShake(false)}>
          <label>{t('Verification Code')}
            <Field icon="key" type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={djCode} onChange={(e) => setDjCode(e.target.value.replace(/\D/g, ''))} autoFocus autoCorrect="off" autoCapitalize="off" />
            <small>{t('The code from your authenticator app, or the one we emailed you.')}</small>
          </label>
          <button className="signin-btn" type="submit" disabled={busy || djCode.length !== 6}>{t('Verify')}</button>
        </form>
      ) : (
      <form onSubmit={submit} autoComplete="on" className={shake ? 'shake' : undefined} onAnimationEnd={() => setShake(false)}>
        {second ? (
          <>
            {cfg.twofa!.fields.map((f, i) => (
              <label key={f.name}>{f.label}
                <Field icon="key" type="text" name={f.name} inputMode="numeric" autoComplete="one-time-code" autoFocus={i === 0} autoCorrect="off" autoCapitalize="off" />
                {f.hint && <small>{f.hint}</small>}
              </label>))}
            <input type="hidden" name="do" value="2fa" />
            <button className="signin-btn" type="submit" disabled={busy}>{t('Verify')}</button>
          </>
        ) : (
          <>
            <Field icon="user" type="text" name="userid" placeholder={t('Email or Username')} aria-label={t('Email or Username')} autoComplete="username" autoFocus autoCorrect="off" autoCapitalize="off" required />
            <Field icon="lock" reveal type="password" name="passwd" maxLength={128} placeholder={t('Password')} aria-label={t('Password')} autoComplete="current-password" required />
            {check.widget ?? (cfg.challenge && <Html html={cfg.challenge} className="signin-challenge" />)}
            <div className="signin-actions">
              <button className="signin-btn" type="submit" disabled={busy}>{busy ? <><span className="signin-spin" aria-hidden="true" /> {t('Verifying')}</> : t('Log In')}</button>
              {reset && cfg.allowReset && <a href="#/reset" className="signin-forgot">{t('Forgot My Password')}</a>}
            </div>
          </>
        )}
      </form>
      )}
      {!second && !dj && sso.length > 0 && (
        <div className="signin-ext"><hr />{sso.map((p) => <a key={p.id} href={p.start} className="signin-sso">{t('Sign in with %s', p.name)}</a>)}</div>
      )}
      {!second && !dj && sso.length === 0 && cfg.external.length > 0 && (
        <div className="signin-ext"><hr />{cfg.external.map((h, i) => <Html key={i} html={h} className="signin-extlink" />)}</div>
      )}
    </>
  )
}

function ResetRequest({ cfg }: { cfg: Config }) {
  const [sent, setSent] = useState(false)
  const [msg, setMsg] = useState(t('Enter your username or email address below'))
  const [bad, setBad] = useState(false)
  const [busy, setBusy] = useState(false)
  const check = useChallenge('reset')
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true)
    const form = e.currentTarget
    try {
      if (await djangoResetMail(String(new FormData(form).get('userid')), check.token())) setSent(true)
      else {
        const { body } = await call('resetmail', cfg.csrf, form)
        if (body.status === 'sent') setSent(true)
        else { setMsg(body.message || t('Something went wrong')); setBad(true) }
      }
    } catch (x) { setMsg(x instanceof Error && x.message ? t(x.message) : t('Something went wrong')); setBad(true); check.reset() }
    setBusy(false)
  }
  if (!cfg.allowReset) return <><Callout bad>{t('Password resets are disabled')}</Callout><a className="signin-btn" href="#/login">{t('Log In')}</a></>
  if (sent) return (
    <>
      <Callout bad={false}><strong>{t('A confirmation email has been sent')}</strong></Callout>
      <p className="signin-note">{t('If the information provided is valid a password reset email will be sent to the email address you have on file. Follow the link in the email to reset your password.')}</p>
      <a className="signin-btn" href="#/login">{t('Log In')}</a>
    </>
  )
  return (
    <>
      <Callout bad={bad}>{msg}</Callout>
      <form onSubmit={submit}>
        <Field icon="mail" type="text" name="userid" placeholder={t('Email or Username')} aria-label={t('Email or Username')} autoFocus autoCorrect="off" autoCapitalize="off" required />
        {check.widget}
        <div className="signin-actions"><a href="#/login">{t('Back to Log In')}</a><button className="signin-btn" type="submit" disabled={busy}>{t('Send Email')}</button></div>
      </form>
    </>
  )
}

// the link in the reset email: confirm who you are and choose the new password
function ResetSet({ cfg, token }: { cfg: Config; token: string }) {
  const [msg, setMsg] = useState(t('Please enter your username or email'))
  const [bad, setBad] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  // the PHP route signs in from the link alone and asks for the new password afterwards
  const django = apiEnabled()
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget, data = new FormData(form)
    if (django && data.get('passwd1') !== data.get('passwd2')) { setMsg(t('Passwords do not match')); setBad(true); return }
    setBusy(true)
    try {
      if (django && await djangoResetPassword(token, String(data.get('userid')), String(data.get('passwd1')))) { setDone(true); return }
      const { body } = await call('resetpass', cfg.csrf, form)
      if (body.status === 'ok' && body.redirect) { location.href = body.redirect; return }
      setMsg(body.message || t('Invalid login')); setBad(true)
    } catch (x) { setMsg(x instanceof Error && x.message ? t(x.message) : t('Something went wrong')); setBad(true) }
    setBusy(false)
  }
  if (done) return <><Callout bad={false}>{t('Your password has been changed. Sign in with it.')}</Callout><a className="signin-btn" href="#/login">{t('Log In')}</a></>
  return (
    <>
      <Callout bad={bad}>{msg}</Callout>
      <form onSubmit={submit}>
        <input type="hidden" name="token" value={token} />
        <Field icon="mail" type="text" name="userid" placeholder={t('Email or Username')} aria-label={t('Email or Username')} autoFocus autoCorrect="off" autoCapitalize="off" required />
        {django && <Field icon="lock" type="password" name="passwd1" placeholder={t('New Password')} aria-label={t('New Password')} autoComplete="new-password" maxLength={128} reveal required />}
        {django && <Field icon="lock" type="password" name="passwd2" placeholder={t('Confirm New Password')} aria-label={t('Confirm New Password')} autoComplete="new-password" maxLength={128} reveal required />}
        <div className="signin-actions"><span /><button className="signin-btn" type="submit" disabled={busy}>{t('Log In')}</button></div>
      </form>
    </>
  )
}

export default function SignIn() {
  const { cfg, err, load } = useConfig()
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const on = () => setHash(location.hash)
    addEventListener('hashchange', on)
    return () => removeEventListener('hashchange', on)
  }, [])
  const p = hash.replace(/^#\//, '').split('/')
  const via = new URLSearchParams(location.search).get('sso')
  if (!cfg) return <Shell cfg={null}>{err ? <Callout bad>{err}</Callout> : <p className="signin-note">{t('Loading…')}</p>}</Shell>
  if (via === 'ok') return <Gate><Shell cfg={cfg}><Finish csrf={cfg.csrf} extra={{}} password={false} /></Shell></Gate>
  if (via === 'code') return <Shell cfg={cfg}><SsoCode csrf={cfg.csrf} /></Shell>
  return (
    <Shell cfg={cfg}>
      {(via === 'denied' || via === 'error') && <Callout bad>{via === 'denied' ? t('Access denied. No agent matches that account.') : t('Single sign-on failed. Try again.')}</Callout>}
      {p[0] === 'reset' ? (p[1] ? <ResetSet cfg={cfg} token={decodeURIComponent(p[1])} /> : <ResetRequest cfg={cfg} />) : <Login cfg={cfg} reload={() => load()} key={cfg.csrf + (cfg.twofa ? '2' : '1')} />}
    </Shell>
  )
}
