import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import QRCode from 'qrcode'
import { t } from './i18n'
import { fetchShell } from './api'
import { djangoSignOut, twoFactorConfirm, twoFactorStart, twoFactorStatus, type TwoFactor, type TwoFactorStart } from './django'

/* Two-factor authentication is mandatory. Until it is set up this page is all an agent gets: the app behind it is not
   mounted, so nothing else is loaded or reachable from here. */

function Page({ children }: { children: ReactNode }) {
  return (
    <div className="signin">
      <main className="signin-box">
        <h1 className="signin-title">{t('Set up two-factor authentication')}</h1>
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
  const [logout, setLogout] = useState('/scp/login.php')
  useEffect(() => { fetchShell().then((sh) => setLogout(sh.logout)).catch(() => {}) }, [])

  useEffect(() => {
    setQr('')
    if (start?.otpauth_uri) QRCode.toDataURL(start.otpauth_uri, { width: 220, margin: 1 }).then(setQr).catch(() => {})
  }, [start])

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setErr('')
    try { await fn() } catch (e) { setErr(e instanceof Error ? e.message : t('Something went wrong')) }
    setBusy(false)
  }
  const begin = (e: FormEvent) => { e.preventDefault(); run(async () => { setStart((await twoFactorStart(method, password)) ?? null); setPassword('') }) }
  const confirm = (e: FormEvent) => { e.preventDefault(); run(async () => { await twoFactorConfirm(code.trim()); onDone() }) }

  return (
    <Page>
      <div className="signin-callout" role="status">{t('Your help desk requires two-factor authentication. Set it up to continue.')}</div>
      {err && <div className="signin-callout" data-bad role="alert">{err}</div>}
      {!start ? (
        <form onSubmit={begin}>
          <div role="radiogroup" aria-label={t('Method')} style={{ display: 'grid', gap: 8, margin: '0 0 14px' }}>
            <label><input type="radio" name="m" checked={method === 'authenticator'} onChange={() => setMethod('authenticator')} /> <strong>{t('Authenticator app')}</strong><br /><small>{t('Codes from an app such as Google Authenticator, Microsoft Authenticator or Aegis.')}</small></label>
            <label><input type="radio" name="m" checked={method === 'email'} onChange={() => setMethod('email')} /> <strong>{t('Email')}</strong><br /><small>{t('A code is sent to your email address at every sign-in.')}</small></label>
          </div>
          <div className="signin-field"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder={t('Your password')} aria-label={t('Your password')} autoComplete="current-password" autoFocus required /></div>
          <div className="signin-actions"><button className="signin-btn" type="submit" disabled={busy || !password}>{t('Continue')}</button></div>
        </form>
      ) : (
        <form onSubmit={confirm}>
          {start.method === 'authenticator' ? (
            <>
              <p>{t('1. Scan this code with your authenticator app.')}</p>
              <p style={{ textAlign: 'center' }}>{qr ? <img src={qr} width={220} height={220} alt={t('QR code')} style={{ background: '#fff', borderRadius: 8 }} /> : null}</p>
              <p><small>{t('Cannot scan? Enter this key in the app:')}</small><br /><code style={{ wordBreak: 'break-all' }}>{start.secret}</code> · <a href={start.otpauth_uri}>{t('Open in the app')}</a></p>
              <p>{t('2. Enter the 6-digit code the app shows.')}</p>
            </>
          ) : <p>{t('A code was sent to %s. Enter it here.', start.sent_to ?? '')}</p>}
          <div className="signin-field"><input type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} pattern="[0-9]{6}" value={code} onChange={(e) => setCode(e.target.value)} placeholder={t('Verification Code')} aria-label={t('Verification Code')} autoFocus required /></div>
          <div className="signin-actions">
            <button className="signin-btn" type="submit" disabled={busy || code.trim().length !== 6}>{t('Verify')}</button>
            <button type="button" className="signin-forgot" onClick={() => { setStart(null); setCode(''); setErr('') }}>{t('Back')}</button>
          </div>
        </form>
      )}
      <p style={{ textAlign: 'center', marginTop: 16 }}><a href={logout} onClick={() => { void djangoSignOut() }}>{t('Log Out')}</a></p>
    </Page>
  )
}

/** The app, once two-factor authentication is set up; the setup page until then. */
export default function Gate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<TwoFactor | null | undefined>(undefined)
  useEffect(() => { twoFactorStatus().then((s) => setState(s ?? null)) }, [])
  if (state === undefined) return null
  if (state?.setup_required) return <Setup onDone={() => setState({ ...state, setup_required: false, enabled: true })} />
  return <>{children}</>
}
