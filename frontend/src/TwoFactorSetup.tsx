import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import QRCode from 'qrcode'
import { t } from './i18n'
import { fetchShell } from './api'
import { changePassword } from './api'
import { signOut, passwordChangeRequired, twoFactorConfirm, twoFactorStart, twoFactorStatus, type TwoFactor, type TwoFactorStart } from './django'

/* Two-factor authentication is mandatory. Until it is set up this page is all an agent gets: the app behind it is not
   mounted, so nothing else is loaded or reachable from here. */

const Ico = ({ d, size = 20 }: { d: string; size?: number }) => (
  <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
)
const SHIELD = 'M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3zM9 12l2 2 4-4'
const PHONE = 'M8 2h8a2 2 0 012 2v16a2 2 0 01-2 2H8a2 2 0 01-2-2V4a2 2 0 012-2zM11 18h2'
const MAIL = 'M3 6h18v12H3zM3 7l9 6 9-6'
const LOCK = 'M7 11V8a5 5 0 0110 0v3M5 11h14v10H5z'
const CHECK = 'M5 12l5 5 9-10'

function Page({ step, children }: { step: 1 | 2 | 0; children: ReactNode }) {
  return (
    <div className="signin">
      <main className="signin-box tf-box">
        <header className="tf-head">
          <div className="tf-shield"><Ico d={SHIELD} size={26} /></div>
          <h1>{step === 0 ? t('Choose a new password') : t('Set up two-factor authentication')}</h1>
          <p>{step === 0 ? t('Your administrator requires you to change your password before you continue.') : t('Your help desk requires an extra step at sign-in. Set it up once to continue.')}</p>
        </header>
        {step !== 0 && <ol className="tf-steps" aria-label={t('Progress')}>
          <li className={step > 1 ? 'done' : undefined} aria-current={step === 1 ? 'step' : undefined}><span>{step > 1 ? <Ico d={CHECK} size={13} /> : '1'}</span>{t('Method')}</li>
          <i aria-hidden="true" />
          <li aria-current={step === 2 ? 'step' : undefined}><span>2</span>{t('Verify')}</li>
        </ol>}
        {children}
      </main>
    </div>
  )
}

function Setup({ onDone }: { onDone: () => void }) {
  const [method, setMethod] = useState<'authenticator' | 'email'>('authenticator')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [start, setStart] = useState<TwoFactorStart | null>(null)
  const [qr, setQr] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)
  const [logout, setLogout] = useState('')
  useEffect(() => { fetchShell().then((sh) => setLogout(sh.logout)).catch(() => {}) }, [])

  useEffect(() => {
    setQr('')
    if (start?.otpauth_uri) QRCode.toDataURL(start.otpauth_uri, { width: 440, margin: 0 }).then(setQr).catch(() => {})
  }, [start])

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setErr('')
    try { await fn() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
    setBusy(false)
  }
  const begin = (e: FormEvent) => { e.preventDefault(); run(async () => { setStart((await twoFactorStart(method, password)) ?? null); setPassword('') }) }
  const confirm = (e: FormEvent) => { e.preventDefault(); run(async () => { await twoFactorConfirm(code.trim()); onDone() }) }
  const copy = () => navigator.clipboard?.writeText(start?.secret ?? '').then(() => { setCopied(true); setTimeout(() => setCopied(false), 1800) }).catch(() => {})

  const methods: { id: 'authenticator' | 'email'; icon: string; title: string; text: string }[] = [
    { id: 'authenticator', icon: PHONE, title: t('Authenticator app'), text: t('Codes from an app such as Google Authenticator, Microsoft Authenticator or Aegis. Works offline.') },
    { id: 'email', icon: MAIL, title: t('Email'), text: t('A code is sent to your email address at every sign-in.') },
  ]

  return (
    <Page step={start ? 2 : 1}>
      {err && <div className="signin-callout" data-bad role="alert">{err}</div>}
      {!start ? (
        <form className="tf-form" onSubmit={begin}>
          <fieldset className="tf-methods">
            <legend>{t('Choose a method')}</legend>
            {methods.map((m) => (
              <label key={m.id} className="tf-card">
                <input type="radio" name="method" value={m.id} checked={method === m.id} onChange={() => setMethod(m.id)} />
                <span className="tf-ico"><Ico d={m.icon} /></span>
                <span className="tf-txt"><strong>{m.title}</strong><span>{m.text}</span></span>
                <span className="tf-tick" aria-hidden="true"><Ico d={CHECK} size={12} /></span>
              </label>
            ))}
          </fieldset>
          <div>
            <label className="tf-label" htmlFor="tf-pw">{t('Confirm your password')}</label>
            <div className="signin-field">
              <span className="signin-fi"><Ico d={LOCK} size={18} /></span>
              <input id="tf-pw" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder={t('Your password')} autoComplete="current-password" autoFocus required />
            </div>
          </div>
          <button className="signin-btn tf-btn" type="submit" disabled={busy || !password}>{busy ? <><span className="signin-spin" aria-hidden="true" /> {t('Please wait')}</> : t('Continue')}</button>
        </form>
      ) : (
        <form className="tf-form" onSubmit={confirm}>
          {start.method === 'authenticator' ? (
            <>
              <p className="tf-help"><strong>{t('Scan this QR code')}</strong> {t('with your authenticator app.')}</p>
              <div className="tf-qr">{qr ? <img src={qr} alt={t('QR code for your authenticator app')} /> : <span className="signin-spin" aria-hidden="true" style={{ borderColor: 'rgba(0,0,0,.2)', borderTopColor: '#1e40af' }} />}</div>
              <div className="tf-key">
                <code aria-label={t('Setup key')}>{start.secret}</code>
                <button type="button" onClick={copy}>{copied ? t('Copied') : t('Copy')}</button>
              </div>
              <p className="tf-help">{t('Cannot scan? Enter the key above in the app, or')} <a href={start.otpauth_uri}>{t('open it in the app')}</a>.</p>
            </>
          ) : <p className="tf-help">{t('A code was sent to %s. It is valid for 6 minutes.', start.sent_to ?? '')}</p>}
          <div>
            <label className="tf-label" htmlFor="tf-code">{t('Enter the 6-digit code')}</label>
            <div className="signin-field"><input id="tf-code" className="tf-code" type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="[0-9]{6}" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} placeholder="000000" autoFocus required /></div>
          </div>
          <button className="signin-btn tf-btn" type="submit" disabled={busy || code.length !== 6}>{busy ? <><span className="signin-spin" aria-hidden="true" /> {t('Verifying')}</> : t('Verify and finish')}</button>
          <button type="button" className="tf-back" onClick={() => { setStart(null); setCode(''); setErr('') }}>← {t('Back')}</button>
        </form>
      )}
      <p className="tf-foot"><a href={logout || '#/'} onClick={(e) => { e.preventDefault(); void signOut(logout) }}>{t('Log Out')}</a></p>
    </Page>
  )
}

function ForcedPassword({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ current: '', passwd1: '', passwd2: '' })
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [logout, setLogout] = useState('')
  useEffect(() => { fetchShell().then((sh) => setLogout(sh.logout)).catch(() => {}) }, [])
  const go = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr('')
    try { await changePassword('', f); onDone() } catch (x) { setErr(x instanceof Error ? x.message : t('Something went wrong')) }
    setBusy(false)
  }
  const field = (k: keyof typeof f, label: string, auto: string) => (
    <div>
      <label className="tf-label" htmlFor={'pw-' + k}>{label}</label>
      <div className="signin-field"><span className="signin-fi"><Ico d={LOCK} size={18} /></span>
        <input id={'pw-' + k} type="password" maxLength={128} autoComplete={auto} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} required autoFocus={k === 'current'} /></div>
    </div>
  )
  return (
    <Page step={0}>
      {err && <div className="signin-callout" data-bad role="alert">{err}</div>}
      <form className="tf-form" onSubmit={go}>
        {field('current', t('Current Password'), 'current-password')}
        {field('passwd1', t('Enter a new password'), 'new-password')}
        {field('passwd2', t('Confirm new password'), 'new-password')}
        <button className="signin-btn tf-btn" type="submit" disabled={busy || !f.current || !f.passwd1 || !f.passwd2}>{busy ? <><span className="signin-spin" aria-hidden="true" /> {t('Please wait')}</> : t('Change Password')}</button>
      </form>
      <p className="tf-foot"><a href={logout || '#/'} onClick={(e) => { e.preventDefault(); void signOut(logout) }}>{t('Log Out')}</a></p>
    </Page>
  )
}

/** The app, once two-factor authentication is set up; the setup page until then. */
export default function Gate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<TwoFactor | null | undefined>(undefined)
  const [mustChange, setMustChange] = useState(false)
  useEffect(() => { Promise.all([twoFactorStatus(), passwordChangeRequired()]).then(([s, p]) => { setMustChange(p); setState(s ?? null) }) }, [])
  if (state === undefined) return null
  // first the new password (nothing else works until then), then the second factor
  if (mustChange) return <ForcedPassword onDone={() => { setMustChange(false); twoFactorStatus().then((s) => setState(s ?? null)) }} />
  if (state?.setup_required) return <Setup onDone={() => setState({ ...state, setup_required: false, enabled: true })} />
  return <>{children}</>
}
