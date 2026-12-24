import { useChallenge } from './Challenge'
import { useEffect, useState, type FormEvent } from 'react'
import { t } from './i18n'
import { Html } from './Html'
import { djangoCode, djangoProviders, djangoResetMail, djangoResetPassword, djangoScreen, djangoSignIn, enter, type SsoProvider } from './django'
import Gate from './TwoFactorSetup'

/* The sign-in and password reset screens. */
type Config = { message: string; banner: string; allowReset: boolean; company: string; logo: string }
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

// past the second factor (or its set-up): into the panel
function Enter() {
  useEffect(() => { enter(HOME) }, [])
  return <p className="signin-note">{t('Loading…')}</p>
}

// the second factor after a single sign-on (the password sign-in has its own, inside the form)
function SsoCode() {
  const [code, setCode] = useState('')
  const [msg, setMsg] = useState(t('Enter the verification code from your two-factor method.'))
  const [bad, setBad] = useState(false)
  const [busy, setBusy] = useState(false)
  const [ok, setOk] = useState(false)
  if (ok) return <Gate><Enter /></Gate>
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
        <a className="signin-back" href="/" aria-label={t('Back to Main')}>←</a>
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
  useEffect(() => {
    void djangoScreen().then((d) => {
      if (!d) { setErr(t('Something went wrong')); return }
      if (d.signed_in) { enter(HOME); return }
      setCfg({ message: d.title || t('Authentication Required'), banner: d.banner, company: d.company, allowReset: d.allow_reset, logo: d.logo })
    })
  }, [])
  return { cfg, err }
}

function Login({ cfg }: { cfg: Config }) {
  const [msg, setMsg] = useState(cfg.message)
  const [bad, setBad] = useState(false)
  const [reset, setReset] = useState(false)
  const [busy, setBusy] = useState(false)
  const [shake, setShake] = useState(false)
  const [asked, setAsked] = useState(false) // the second factor is asked for
  const [done, setDone] = useState(false)
  const [sso, setSso] = useState<SsoProvider[]>([])
  useEffect(() => { void djangoProviders().then(setSso) }, [])
  const [code, setCode] = useState('')
  const check = useChallenge('agent')

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    setBusy(true)
    const values = Object.fromEntries(new FormData(form) as unknown as Iterable<[string, string]>)
    const via = await djangoSignIn(values.userid ?? '', values.passwd ?? '', check.token())
    if (via === 'code') {
      setAsked(true); setMsg(t('Enter the verification code from your two-factor method.')); setBad(false); setBusy(false)
      return
    }
    if (via === 'ok') { setDone(true); return }
    check.reset() // a token is good for one try
    setMsg(via.error ? t(via.error) : t('Something went wrong')); setBad(true); setShake(true); setBusy(false)
    const pw = form.elements.namedItem('passwd') as HTMLInputElement
    pw.value = ''; pw.focus(); setReset(true)
  }

  async function submitCode(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    setBusy(true)
    try {
      if (!(await djangoCode(code.trim()))) { setMsg(t('Invalid Code')); setBad(true); setShake(true); setCode(''); setBusy(false); return }
      setDone(true)
      return
    } catch { setMsg(t('Something went wrong')); setBad(true) }
    setBusy(false)
  }

  if (done) return <Gate><Enter /></Gate>
  return (
    <>
      <Callout bad={bad}>{msg}</Callout>
      {cfg.banner && <Html html={cfg.banner} className="signin-banner" />}
      {asked ? (
        <form onSubmit={submitCode} autoComplete="off" className={shake ? 'shake' : undefined} onAnimationEnd={() => setShake(false)}>
          <label>{t('Verification Code')}
            <Field icon="key" type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} autoFocus autoCorrect="off" autoCapitalize="off" />
            <small>{t('The code from your authenticator app, or the one we emailed you.')}</small>
          </label>
          <button className="signin-btn" type="submit" disabled={busy || code.length !== 6}>{t('Verify')}</button>
        </form>
      ) : (
        <form onSubmit={submit} autoComplete="on" className={shake ? 'shake' : undefined} onAnimationEnd={() => setShake(false)}>
          <Field icon="user" type="text" name="userid" placeholder={t('Email or Username')} aria-label={t('Email or Username')} autoComplete="username" autoFocus autoCorrect="off" autoCapitalize="off" required />
          <Field icon="lock" reveal type="password" name="passwd" maxLength={128} placeholder={t('Password')} aria-label={t('Password')} autoComplete="current-password" required />
          {check.widget}
          <div className="signin-actions">
            <button className="signin-btn" type="submit" disabled={busy}>{busy ? <><span className="signin-spin" aria-hidden="true" /> {t('Verifying')}</> : t('Log In')}</button>
            {reset && cfg.allowReset && <a href="#/reset" className="signin-forgot">{t('Forgot My Password')}</a>}
          </div>
        </form>
      )}
      {!asked && sso.length > 0 && (
        <div className="signin-ext"><hr />{sso.map((p) => <a key={p.id} href={p.start} className="signin-sso">{t('Sign in with %s', p.name)}</a>)}</div>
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
      else { setMsg(t('Something went wrong')); setBad(true) }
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
function ResetSet({ token }: { token: string }) {
  const [msg, setMsg] = useState(t('Please enter your username or email'))
  const [bad, setBad] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget, data = new FormData(form)
    if (data.get('passwd1') !== data.get('passwd2')) { setMsg(t('Passwords do not match')); setBad(true); return }
    setBusy(true)
    try {
      if (await djangoResetPassword(token, String(data.get('userid')), String(data.get('passwd1')))) { setDone(true); return }
      setMsg(t('Something went wrong')); setBad(true)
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
        <Field icon="lock" type="password" name="passwd1" placeholder={t('New Password')} aria-label={t('New Password')} autoComplete="new-password" maxLength={128} reveal required />
        <Field icon="lock" type="password" name="passwd2" placeholder={t('Confirm New Password')} aria-label={t('Confirm New Password')} autoComplete="new-password" maxLength={128} reveal required />
        <div className="signin-actions"><span /><button className="signin-btn" type="submit" disabled={busy}>{t('Log In')}</button></div>
      </form>
    </>
  )
}

export default function SignIn() {
  const { cfg, err } = useConfig()
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const on = () => setHash(location.hash)
    addEventListener('hashchange', on)
    return () => removeEventListener('hashchange', on)
  }, [])
  const p = hash.replace(/^#\//, '').split('/')
  const via = new URLSearchParams(location.search).get('sso')
  if (!cfg) return <Shell cfg={null}>{err ? <Callout bad>{err}</Callout> : <p className="signin-note">{t('Loading…')}</p>}</Shell>
  if (via === 'ok') return <Gate><Shell cfg={cfg}><Enter /></Shell></Gate>
  if (via === 'code') return <Shell cfg={cfg}><SsoCode /></Shell>
  return (
    <Shell cfg={cfg}>
      {(via === 'denied' || via === 'error') && <Callout bad>{via === 'denied' ? t('Access denied. No agent matches that account.') : t('Single sign-on failed. Try again.')}</Callout>}
      {p[0] === 'reset' ? (p[1] ? <ResetSet token={decodeURIComponent(p[1])} /> : <ResetRequest cfg={cfg} />) : <Login cfg={cfg} />}
    </Shell>
  )
}
