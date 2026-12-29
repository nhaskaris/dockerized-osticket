import { useEffect, useState } from 'react'
import { Dialog } from './Actions'
import { twoFactorConfirm, twoFactorOff, twoFactorStart, twoFactorStatus, type TwoFactor, type TwoFactorStart } from './django'
import { AuthError, changeAvatar, changePassword, fetchDirectory, fetchProfile, saveProfile, type DirPage, type Profile as ProfileData, type ProfileValues } from './api'
import RichEditor from './RichEditor'
import { t } from './i18n'
import { getPref, setPref } from './theme'
import { SkPage } from './Skeleton'

const msg = (e: unknown) => (e instanceof Error ? e.message : t('Something went wrong'))
const fail = (e: unknown, set: (m: string) => void) => { if (e instanceof AuthError) location.href = '/scp/login.php'; else set(msg(e)) }

/* ---- agent directory ---- */
export function Directory() {
  const [q, setQ] = useState('')
  const [did, setDid] = useState(0)
  const [applied, setApplied] = useState({ q: '', did: 0 })
  const [sort, setSort] = useState('name')
  const [dir, setDir] = useState<'asc' | 'desc'>('asc')
  const [page, setPage] = useState(1)
  const [data, setData] = useState<DirPage | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    let live = true
    fetchDirectory({ ...applied, sort, dir, page }).then((d) => { if (live) { setData(d); setErr('') } }).catch((e) => { if (live) fail(e, setErr) })
    return () => { live = false }
  }, [applied, sort, dir, page])
  const pages = data ? Math.max(1, Math.ceil(data.total / data.pageSize)) : 1
  const sortBy = (key: string) => { if (key === sort) setDir(dir === 'asc' ? 'desc' : 'asc'); else { setSort(key); setDir('asc') } setPage(1) }
  const th = (key: string, label: string) => <th aria-sort={sort === key ? (dir === 'asc' ? 'ascending' : 'descending') : undefined}><button type="button" onClick={() => sortBy(key)}>{label}{sort === key ? (dir === 'asc' ? ' ▲' : ' ▼') : ''}</button></th>
  return (
    <div className="users">
      <div className="usershead"><h1>{t('Agents')}</h1></div>
      <form className="row" onSubmit={(e) => { e.preventDefault(); setApplied({ q, did }); setPage(1) }}>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} aria-label={t('Search')} placeholder={t('Search')} />
        <select value={did} onChange={(e) => setDid(Number(e.target.value))} aria-label={t('Department')}>
          <option value={0}>— {t('All Departments')} —</option>
          {data?.depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
        <button type="submit" className="btn">{t('Filter')}</button>
      </form>
      {err && <div className="state err" role="alert">{err}</div>}
      {!data && !err && <SkPage />}
      {data && (data.rows.length === 0 ? <div className="state">{t('No agents found!')}</div> : (
        <>
          <table className="utable">
            <thead><tr>{th('name', t('Name'))}{th('dept', t('Department'))}{th('email', t('Email Address'))}{th('phone', t('Phone Number'))}{th('ext', t('Extension'))}{th('mobile', t('Mobile Number'))}</tr></thead>
            <tbody>{data.rows.map((a) => <tr key={a.id}><td>{a.name}</td><td>{a.dept}</td><td><a href={'mailto:' + a.email}>{a.email}</a></td><td>{a.phone}</td><td>{a.ext}</td><td>{a.mobile}</td></tr>)}</tbody>
          </table>
          <div className="pager">
            {t('%1$s–%2$s of %3$s', (data.page - 1) * data.pageSize + 1, Math.min(data.total, data.page * data.pageSize), data.total)}
            <button disabled={page <= 1} onClick={() => setPage(page - 1)}>{t('Previous')}</button>
            <button disabled={page >= pages} onClick={() => setPage(page + 1)}>{t('Next')}</button>
          </div>
        </>
      ))}
    </div>
  )
}

/* ---- change password ---- */
function PasswordDialog({ csrf, onClose, onDone }: { csrf: string; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ current: '', passwd1: '', passwd2: '' })
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  async function go() {
    setBusy(true); setErr('')
    try { await changePassword(csrf, f); onDone() } catch (e) { fail(e, setErr); setBusy(false) }
  }
  const field = (k: keyof typeof f, label: string) => <label className="dfield"><span>{label}</span><input type="password" autoComplete={k === 'current' ? 'current-password' : 'new-password'} maxLength={128} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>
  return (
    <Dialog title={t('Change Password')} onClose={onClose}>
      {err && <p className="error" role="alert">{err}</p>}
      {field('current', t('Current Password'))}
      {field('passwd1', t('Enter a new password'))}
      {field('passwd2', t('Confirm Password'))}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !f.current || !f.passwd1} onClick={go}>{busy ? t('Working…') : t('Update')}</button>
      </div>
    </Dialog>
  )
}

/* ---- appearance: saved in this browser as you click ---- */
const ICONS = {
  light: <><circle cx="12" cy="12" r="4" /><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4l1.4-1.4M17 7l1.4-1.4" /></>,
  dark: <path d="M20 14.5A8 8 0 019.5 4 8 8 0 1020 14.5z" />,
  system: <><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /></>,
  contrast: <><circle cx="12" cy="12" r="9" /><path d="M12 3v18" /><path d="M12 3a9 9 0 010 18z" fill="currentColor" /></>,
}
function Appearance({ onTheme }: { onTheme: (v: string) => void }) {
  const [, tick] = useState(0)
  const theme = getPref('st-theme', 'system')
  const preset = getPref('st-preset', 'blue')
  const contrast = document.documentElement.dataset.contrast === '1'
  const motion = document.documentElement.dataset.motion === 'reduce'
  const pref = (k: string, v: string | null) => { setPref(k, v); tick((n) => n + 1) }
  const themes: ['light' | 'dark' | 'system' | 'contrast', string, string][] = [
    ['light', t('Light'), t('Clean and bright')], ['dark', t('Dark'), t('Easy on the eyes')], ['system', t('System'), t('Match your device')], ['contrast', t('High Contrast'), t('Maximum accessibility')],
  ]
  const presets: [string, string][] = [['blue', t('Default Blue')], ['emerald', t('Emerald')], ['purple', t('Purple')], ['rose', t('Rose')], ['orange', t('Orange')], ['slate', t('Slate')]]
  return (
    <div className="appr">
      <p className="muted">{t('Customize how your workspace looks and feels. Saved in this browser.')}</p>
      <h4 id="appr-theme">{t('Color Theme')}</h4>
      <div className="appr-grid2" role="radiogroup" aria-labelledby="appr-theme">
        {themes.map(([k, l, d]) => (
          <button key={k} type="button" className="appr-card" role="radio" aria-checked={theme === k} onClick={() => { onTheme(k); tick((n) => n + 1) }}>
            <span className="appr-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{ICONS[k]}</svg></span>
            <span><strong>{l}</strong><small>{d}</small></span>
          </button>))}
      </div>
      <h4 id="appr-preset">{t('Color Preset')}</h4>
      <div className="appr-grid3" role="radiogroup" aria-labelledby="appr-preset">
        {presets.map(([k, l]) => (
          <button key={k} type="button" className="appr-card" role="radio" aria-checked={preset === k} onClick={() => pref('st-preset', k)}>
            <span className={'appr-dot dot-' + k} /><strong>{l}</strong>
          </button>))}
      </div>
      <h4>{t('Accessibility')}</h4>
      <div className="appr-toggle">
        <span><strong id="lbl-contrast">{t('High contrast mode')}</strong><small>{t('Increase contrast for better visibility')}</small></span>
        <button type="button" className="appr-switch" role="switch" aria-checked={contrast} aria-labelledby="lbl-contrast" onClick={() => {
          // leaving the High Contrast theme card on while switching the toggle off would be a contradiction
          if (theme === 'contrast') onTheme('light')
          pref('st-contrast', contrast ? '0' : '1')
        }} />
      </div>
      <div className="appr-toggle">
        <span><strong id="lbl-motion">{t('Reduce motion')}</strong><small>{t('Minimize animations and transitions')}</small></span>
        <button type="button" className="appr-switch" role="switch" aria-checked={motion} aria-labelledby="lbl-motion" onClick={() => pref('st-motion', motion ? 'full' : 'reduce')} />
      </div>
      <div className="appr-reset">
        <span><strong>{t('Reset appearance settings')}</strong><small>{t('Restore all appearance settings to their defaults')}</small></span>
        <button type="button" className="btn" onClick={() => { ['st-theme', 'st-preset', 'st-contrast', 'st-motion'].forEach((k) => setPref(k, null)); onTheme('system'); setPref('st-theme', null); tick((n) => n + 1) }}>{t('Reset to defaults')}</button>
      </div>
    </div>
  )
}

/* ---- two-factor authentication (served by the Django backend) ---- */
function TwoFactorBox() {
  const [st, setSt] = useState<TwoFactor | null | undefined>(undefined)
  const [start, setStart] = useState<TwoFactorStart | null>(null)
  const [method, setMethod] = useState<'authenticator' | 'email'>('authenticator')
  const [password, setPassword] = useState('')
  const [offPassword, setOffPassword] = useState('')
  const [code, setCode] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const load = () => twoFactorStatus().then((s) => setSt(s ?? null))
  useEffect(() => { load() }, [])
  if (st === undefined) return null
  if (!st) { // no Django session (signed in before it existed, or an account Django cannot sign in): a new sign-in creates it
    return <><h3>{t('Two-factor authentication')}</h3><p className="muted">{t('To set up two-factor authentication, sign out and sign in again.')}</p></>
  }
  const run = async (fn: () => Promise<void>) => { setBusy(true); setErr(''); try { await fn() } catch (e) { setErr(msg(e)) } setBusy(false) }
  const names = { authenticator: t('Authenticator app'), email: t('Email') }
  return (
    <>
      <h3>{t('Two-factor authentication')}</h3>
      {st.setup_required && <div className="state err" role="alert">{t('Two-factor authentication is required. Set it up to continue.')}</div>}
      {err && <div className="state err" role="alert">{err}</div>}
      {st.enabled && !start && (
        <div className="dfield">
          <p>{t('On')}: <strong>{st.method ? names[st.method] : ''}</strong></p>
          {!st.required && (
            <div className="pf-inline">
              <input type="password" value={offPassword} onChange={(e) => setOffPassword(e.target.value)} placeholder={t('Your password')} aria-label={t('Your password')} autoComplete="current-password" />
              <button type="button" className="btn" disabled={busy || !offPassword} onClick={() => run(async () => { await twoFactorOff(offPassword); setOffPassword(''); await load() })}>{t('Turn off')}</button>
            </div>
          )}
        </div>
      )}
      {!start && (
        <div className="dfield">
          <span>{st.enabled ? t('Change the method') : t('Choose a method')}</span>
          <select value={method} onChange={(e) => setMethod(e.target.value as 'authenticator' | 'email')}>{st.methods.map((m) => <option key={m.id} value={m.id}>{names[m.id]}</option>)}</select>
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder={t('Your password')} aria-label={t('Your password')} autoComplete="current-password" />
          <button type="button" className="btn" disabled={busy || !password} onClick={() => run(async () => { setStart((await twoFactorStart(method, password)) ?? null); setPassword('') })}>{t('Continue')}</button>
        </div>
      )}
      {start && (
        <div className="dfield">
          {start.method === 'authenticator' ? (
            <>
              <p>{t('Add this key to your authenticator app (or open the link on your phone), then enter the 6-digit code it shows.')}</p>
              <p><code>{start.secret}</code> · <a href={start.otpauth_uri}>{t('Open in the app')}</a></p>
            </>
          ) : <p>{t('A code was sent to %s. Enter it here.', start.sent_to ?? '')}</p>}
          <input type="text" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} placeholder={t('Verification Code')} aria-label={t('Verification Code')} />
          <button type="button" className="btn" disabled={busy || code.length !== 6} onClick={() => run(async () => { await twoFactorConfirm(code); setStart(null); setCode(''); await load() })}>{t('Verify')}</button>
          <button type="button" className="btn" onClick={() => { setStart(null); setCode('') }}>{t('Cancel')}</button>
        </div>
      )}
    </>
  )
}

/* ---- my profile ---- */
// a titled block: the title sits beside its fields on wide screens
const Card = ({ title, children }: { title?: string; children: React.ReactNode }) => (
  <section className={'pf-card' + (title ? '' : ' plain')}>
    {title && <h2>{title}</h2>}
    <div className="pf-grid">{children}</div>
  </section>
)
const TAB_ICONS = {
  account: <><circle cx="12" cy="8" r="4" /><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6" /></>,
  appearance: <><circle cx="12" cy="12" r="9" /><circle cx="8.5" cy="10" r="1" /><circle cx="12" cy="7.5" r="1" /><circle cx="15.5" cy="10" r="1" /></>,
  preferences: <path d="M4 6h10M18 6h2M4 12h2M10 12h10M4 18h10M18 18h2M14 4v4M6 10v4M14 16v4" />,
  signature: <path d="M3 17c3-6 6-9 8-7s-3 8 0 8 4-5 6-4-1 4 4 2M3 21h18" />,
}
type Tab = 'account' | 'appearance' | 'preferences' | 'signature'
export function MyProfile({ onTheme }: { onTheme: (v: string) => void }) {
  const [data, setData] = useState<ProfileData | null>(null)
  const [v, setV] = useState<ProfileValues | null>(null)
  const [tab, setTab] = useState<Tab>('account')
  const [err, setErr] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [pw, setPw] = useState(false)
  const [avatarCode, setAvatarCode] = useState('')
  useEffect(() => {
    fetchProfile().then((d) => { setData(d); setV(d.values); if (d.forcePasswd) setPw(true) }).catch((e) => fail(e, setErr))
  }, [])
  if (!data || !v) return <div className="users">{err ? <div className="state err" role="alert">{err}</div> : <SkPage />}</div>
  const set = <K extends keyof ProfileValues>(k: K, val: ProfileValues[K]) => setV({ ...v, [k]: val })
  async function save() {
    if (!data || !v) return
    setBusy(true); setErr(''); setNote('')
    try {
      const r = await saveProfile(data.csrf, { ...v, ...(avatarCode ? { avatar_code: avatarCode } : {}) })
      setV(r.values); setAvatarCode(''); setNote(t('Profile updated successfully'))
    } catch (e) { fail(e, setErr) }
    setBusy(false)
  }
  const text = (k: 'firstname' | 'lastname' | 'email' | 'phone' | 'phone_ext' | 'mobile', label: string, type = 'text') => <label className="dfield"><span>{label}</span><input type={type} value={v[k]} onChange={(e) => set(k, e.target.value)} /></label>
  const sel = (k: keyof ProfileValues, label: string, opts: [string | number, string][], hint?: string) => (
    <label className="dfield"><span>{label}</span>{hint && <small className="muted">{hint}</small>}
      <select value={String(v[k])} onChange={(e) => set(k, (typeof v[k] === 'number' ? Number(e.target.value) : e.target.value) as never)}>{opts.map(([val, l]) => <option key={val} value={val}>{l}</option>)}</select>
    </label>
  )
  const tabs: [Tab, string][] = [['account', t('Account')], ['appearance', t('Appearance')], ['preferences', t('Preferences')], ['signature', t('Signature')]]
  const sys = '— ' + t('System Default') + ' —'
  const initials = [v.firstname, v.lastname].map((x) => x.trim().charAt(0)).join('').toUpperCase()
  return (
    <div className="users profile">
      <div className="usershead"><h1>{t('My Account Profile')}</h1></div>
      <div className="pf-hero">
        {v.avatar ? <img className="pf-avatar" src={v.avatar} alt="" /> : <span className="pf-avatar" aria-hidden="true">{initials}</span>}
        <div className="pf-who">
          <strong>{v.firstname} {v.lastname}</strong>
          <span>{v.username} · {v.email}</span>
          {v.onvacation && <span className="badge warn">{t('Vacation Mode')}</span>}
        </div>
        {v.avatarChangeable && <button type="button" className="btn" onClick={async () => { try { const r = await changeAvatar(data.csrf); setAvatarCode(r.code); set('avatar', r.avatar) } catch (e) { fail(e, setErr) } }}>↻ {t('Change')}</button>}
      </div>
      {data.notice && <div className="state" role="status">{data.notice}</div>}
      {err && <div className="state err" role="alert">{err}</div>}
      {note && <div className="state ok" role="status">{note}</div>}
      <div className="pf-tabs" role="tablist">{tabs.map(([k, l]) => (
        <button key={k} type="button" role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{TAB_ICONS[k]}</svg>{l}
        </button>))}
      </div>
      <div className="pf-body" key={tab}>
        {tab === 'account' && (
          <>
            <Card title={t('Contact Information')}>
              {text('firstname', t('First Name'))}{text('lastname', t('Last Name'))}
              <div className="pf-wide">{text('email', t('Email Address'), 'email')}</div>
              {text('phone', t('Phone Number'), 'tel')}{text('phone_ext', t('Ext'))}{text('mobile', t('Mobile Number'), 'tel')}
            </Card>
            <Card title={t('Authentication')}>
              <dl className="pf-facts pf-wide">
                {v.backend && <><dt>{t('Backend')}</dt><dd>{v.backend}</dd></>}
                <dt>{t('Username')}</dt><dd>{v.username}</dd>
              </dl>
              {v.passwd && <div className="pf-wide"><button type="button" className="btn" onClick={() => setPw(true)}>⟳ {t('Change Password')}</button></div>}
              <div className="pf-wide"><TwoFactorBox /></div>
            </Card>
            <Card title={t('Status and Settings')}>
              <div className="appr-toggle pf-wide">
                <span><strong id="lbl-vacation">{t('Vacation Mode')}</strong></span>
                <button type="button" className="appr-switch" role="switch" aria-checked={v.onvacation} aria-labelledby="lbl-vacation" onClick={() => set('onvacation', !v.onvacation)} />
              </div>
            </Card>
          </>
        )}
        {tab === 'appearance' && <Card><div className="pf-wide"><Appearance onTheme={onTheme} /></div></Card>}
        {tab === 'preferences' && (
          <>
            <Card title={t('Tickets')}>
              {sel('max_page_size', t('Maximum Page size'), [[0, '— ' + t('System Default') + ' —'], ...Array.from({ length: 10 }, (_, i) => [(i + 1) * 5, t('show %s records', (i + 1) * 5)] as [number, string])])}
              {sel('auto_refresh_rate', t('Auto Refresh Rate'), [[0, '— ' + t('Disabled') + ' —'], ...[...Array(30).keys()].map((n) => n + 1).filter((n) => n <= 10 || n % 2 === 0).map((n) => [n, n === 1 ? t('Every minute') : t('Every %d minutes', n)] as [number, string])], t('Tickets page refresh rate in minutes.'))}
              {sel('default_ticket_queue_id', t('Default Ticket Queue'), [[0, '— ' + t('system default') + ' —'], ...data.queues.map((q) => [q.id, q.name] as [number, string])])}
              {sel('thread_view_order', t('Thread View Order'), [['desc', t('Descending')], ['asc', t('Ascending')], ['', sys]], t('The order of thread entries'))}
              {sel('reply_redirect', t('Reply Redirect'), [['Queue', t('Queue')], ['Ticket', t('Ticket')]], t('Redirect URL used after replying to a ticket.'))}
              {sel('img_att_view', t('Image Attachment View'), [['download', t('Download')], ['inline', t('Inline')]], t('Open image attachments in new tab or directly download. (CTRL + Right Click)'))}
            </Card>
            <Card title={t('Replies')}>
              {sel('default_from_name', t('Default From Name'), [['email', t('Email Address Name')], ['dept', t('Department Name (%s)', t('if public'))], ...(data.hideStaffName ? [] : [['mine', t('My Name')] as [string, string]]), ['', sys]], t('From name to use when replying to a thread'))}
              {sel('default_signature_type', t('Default Signature'), [['none', '— ' + t('None') + ' —'], ['mine', t('My Signature')], ['dept', t('Department Signature (%s)', t('if set'))]], t('This can be selected when replying to a thread'))}
              {sel('editor_spacing', t('Editor Spacing'), [['double', t('Double')], ['single', t('Single')]], t('Set the editor spacing to Single or Double when pressing Enter.'))}
              {sel('default_paper_size', t('Default Paper Size'), [['none', '— ' + t('None') + ' —'], ...data.papers.map((p) => [p.value, p.label] as [string, string])], t('Paper size used when printing tickets to PDF'))}
            </Card>
            <Card title={t('Localization')}>
              <div className="dfield"><span>{t('Time Zone')}</span>
              <select value={v.timezone} onChange={(e) => set('timezone', e.target.value)}>
                <option value="">{t('System Default')}</option>
                {data.zones.map((z) => <option key={z.value} value={z.value}>{z.label}</option>)}
              </select>
              <button type="button" className="btn" onClick={() => set('timezone', Intl.DateTimeFormat().resolvedOptions().timeZone)}>{t('Auto Detect')}</button>
            </div>
              {sel('datetime_format', t('Time Format'), [['relative', t('Relative Time')], ['', sys]])}
              {data.langs.length > 0 && sel('lang', t('Preferred Language'), [['', '— ' + t('Use Browser Preference') + ' —'], ...data.langs.map((l) => [l.code, l.name] as [string, string])])}
              {data.locales.length > 0 && sel('locale', t('Preferred Locale'), [['', t('Use Language Preference')], ...data.locales.map((l) => [l.code, l.name] as [string, string])])}
            </Card>
          </>
        )}
        {tab === 'signature' && (
          <Card title={t('Signature')}>
            <div className="dfield pf-wide">
              <small className="muted">{t('Optional signature used on outgoing emails.')} {t('Signature is made available as a choice, on ticket reply.')}</small>
              <RichEditor initial={v.signature} onChange={(h) => setV((cur) => (cur ? { ...cur, signature: h } : cur))} placeholder={t('Signature')} label={t('Signature')} />
            </div>
          </Card>
        )}
        {tab !== 'appearance' && (
          <div className="pf-save"><button type="button" className="send" disabled={busy} onClick={save}>{busy ? t('Working…') : t('Save Changes')}</button></div>
        )}
      </div>
      {pw && <PasswordDialog csrf={data.csrf} onClose={() => setPw(false)} onDone={() => { setPw(false); setNote(t('Successfully updated')) }} />}
    </div>
  )
}
