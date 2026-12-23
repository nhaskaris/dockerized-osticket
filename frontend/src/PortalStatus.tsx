import { useEffect, useRef, useState, type FormEvent } from 'react'
import { t } from './i18n'
import { ApiError, get, here, post } from './capi'
import { Html } from './Html'
import { useChallenge } from './Challenge'
import { Link, Spinner } from './PortalUi'

type Issue = {
  id: number; title: string; stage: string; severity: string; stageLabel: string; severityLabel: string; services: string[]
  update: string; updated: string; resolved: string; created?: string
}
type Service = { id: number; name: string; description: string; state: string; stateLabel: string; issues: { id: number; title: string; stage: string; stageLabel: string }[] }
type Overview = {
  view: 'overview'; overall: string; flash: Flash | null; range: string; updated: string; ago: number
  health: { day: string; level: number }[]; services: Service[]; serviceChoices: { id: number; name: string }[]; active: Issue[]; history: Issue[]
}
type One = { view: 'issue'; issue: Issue; updates: { stage: string; stageLabel: string; body: string; created: string }[]; flash: Flash | null; subscribe: boolean }
type Flash = { type: 'notice' | 'error'; text: string }

const ICONS: Record<string, string> = {
  ok: 'M12 3a9 9 0 100 18 9 9 0 000-18zM8 12.5l2.7 2.7L16 9.5',
  warn: 'M12 3.5l9 16H3zM12 10v4.5M12 17.6v.1',
  down: 'M12 3a9 9 0 100 18 9 9 0 000-18zM9 9l6 6M15 9l-6 6',
  bell: 'M6 16V11a6 6 0 0112 0v5l1.5 2h-15zM10 20a2 2 0 004 0',
  chev: 'M6 9l6 6 6-6',
  arrow: 'M9 6l6 6-6 6',
}
const Icon = ({ n }: { n: string }) => <svg className="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[n]} /></svg>

const ago = (s: number) => {
  if (s < 60) return t('just now')
  if (s < 3600) { const n = Math.floor(s / 60); return n === 1 ? t('%d minute ago', n) : t('%d minutes ago', n) }
  if (s < 86400) { const n = Math.floor(s / 3600); return n === 1 ? t('%d hour ago', n) : t('%d hours ago', n) }
  const n = Math.floor(s / 86400)
  return n === 1 ? t('%d day ago', n) : t('%d days ago', n)
}

function Chips({ names }: { names: string[] }) {
  const more = names.length > 7
  return (
    <>
      {(more ? names.slice(0, 6) : names).map((n) => <span key={n} className="status-chip">{n}</span>)}
      {more && <details className="chips-more"><summary>{t('+%d more', names.length - 6)}</summary>{names.slice(6).map((n) => <span key={n} className="status-chip">{n}</span>)}</details>}
    </>
  )
}

function IssueRow({ i, resolved }: { i: Issue; resolved?: boolean }) {
  return (
    <div className={`status-issue st-${i.stage} sv-${i.severity}`}>
      <div className="status-issue-head">
        <Link to={`status.php?id=${i.id}`}><strong>{i.title}</strong></Link>
        <span className="head-badges"><span className={`status-badge stage-${i.stage}`}>{i.stageLabel}</span><span className={`status-badge sev-${i.severity}`}>{i.severityLabel}</span></span>
      </div>
      {i.services.length > 0 && <div className="status-affects">{t('Affects')}: <Chips names={i.services} /></div>}
      {i.update && <p className="status-update" style={{ whiteSpace: 'pre-line' }}>{i.update}</p>}
      {i.update && <div className="status-time">{i.updated}</div>}
      {resolved && i.resolved && <div className="status-time">{t('Resolved %s', i.resolved)}</div>}
    </div>
  )
}

function Subscribe({ issue, services, error, setError, onDone }: { issue: number; services: { id: number; name: string }[]; error: string; setError: (m: string) => void; onDone: (m: string) => void }) {
  const [email, setEmail] = useState('')
  const [picked, setPicked] = useState<number[]>([])
  const [challenge, setChallenge] = useState('')
  const [busy, setBusy] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const check = useChallenge('status')
  useEffect(() => { get<{ challenge: string }>('statuschallenge').then((x) => setChallenge(x.challenge)).catch(() => undefined) }, [])
  const fid = `sub-email-${issue}`
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setError('')
    const extra: Record<string, string> = {}
    if (form.current) for (const [k, v] of new FormData(form.current).entries()) if (typeof v === 'string' && !['email', 'services'].includes(k)) extra[k] = v
    try {
      const r = await post<{ message: string }>('statussubscribe', { email, issue, services: picked, challenge: check.token(), ...extra })
      onDone(r.message)
    } catch (x) { check.reset(); setError(x instanceof ApiError ? x.message : t('Something went wrong')) } finally { setBusy(false) }
  }
  return (
    <form ref={form} className="status-subscribe" onSubmit={submit}>
      {error && <div className="status-flash err" role="alert">{error}</div>}
      <label htmlFor={fid}>{issue ? t('Get emailed about this issue') : t('Email address')}</label>
      {!issue && services.length > 0 && (
        <fieldset className="status-sub-services">
          <legend>{t('Which services? Leave all unticked to follow everything.')}</legend>
          {services.map((s) => <label key={s.id}><input type="checkbox" checked={picked.includes(s.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, s.id] : picked.filter((x) => x !== s.id))} /> {s.name}</label>)}
        </fieldset>
      )}
      {check.widget ?? (challenge && <Html html={challenge} />)}
      <div className="row">
        <input id={fid} type="email" required maxLength={255} autoComplete="email" placeholder={t('you@example.com')} value={email} onChange={(e) => setEmail(e.target.value)} />
        <button type="submit" disabled={busy}>{t('Subscribe')}</button>
      </div>
    </form>
  )
}

export function Status() {
  const q = here().q
  const [d, setD] = useState<Overview | One | null>(null)
  const [err, setErr] = useState('')
  const [flash, setFlash] = useState<Flash | null>(null)
  const [subError, setSubError] = useState('')
  const dlg = useRef<HTMLDialogElement>(null)
  const id = q.get('id'); const range = q.get('range')
  useEffect(() => {
    setD(null)
    get<Overview | One>('status', { id: id ?? undefined, range: range ?? undefined }).then((x) => { setD(x); if (x.flash) setFlash(x.flash) }).catch((e) => setErr(e instanceof ApiError ? e.message : t('Something went wrong')))
  }, [id, range])
  if (err) return <div className="status-page"><p><Link to="status.php">&larr; {t('Back to system status')}</Link></p><div className="status-flash err" role="alert">{err}</div></div>
  if (!d) return <Spinner />
  const done = (m: string) => { setFlash({ type: 'notice', text: m }); dlg.current?.close(); window.scrollTo(0, 0) }
  const banner = flash && <div className={`status-flash ${flash.type === 'notice' ? 'ok' : 'err'}`} role={flash.type === 'notice' ? 'status' : 'alert'}>{flash.text}</div>

  if (d.view === 'issue') {
    const i = d.issue
    return (
      <div className="status-page">
        {banner}
        <p><Link to="status.php">&larr; {t('Back to system status')}</Link></p>
        <div className="status-card">
          <div className="status-issue-head">
            <h2 style={{ margin: 0 }}>{i.title}</h2>
            <span className={`status-badge stage-${i.stage}`}>{i.stageLabel}</span><span className={`status-badge sev-${i.severity}`}>{i.severityLabel}</span>
          </div>
          <div className="status-time">{t('Opened %s', i.created ?? '')}{i.resolved ? ` · ${t('Resolved %s', i.resolved)}` : ''}</div>
          {i.services.length > 0 && <div className="status-affects">{t('Affects')}: <Chips names={i.services} /></div>}
        </div>
        <div className="status-card">
          <h2>{t('Updates')}</h2>
          <ol className="status-timeline">
            {d.updates.map((u, n) => (
              <li key={n}>
                <div className="status-time">{u.stage && <><span className={`status-badge stage-${u.stage}`}>{u.stageLabel}</span> </>}{u.created}</div>
                <p className="status-update" style={{ whiteSpace: 'pre-line' }}>{u.body}</p>
              </li>
            ))}
          </ol>
          {d.updates.length === 0 && <p className="status-empty">{t('No updates yet.')}</p>}
        </div>
        {d.subscribe && <div className="status-card"><Subscribe issue={i.id} services={[]} error={subError} setError={setSubError} onDone={done} /></div>}
      </div>
    )
  }

  const title: Record<string, string> = { operational: t('All Systems Operational'), degraded: t('Some Systems Have Issues'), outage: t('Some Systems Are Down') }
  const short: Record<string, string> = { operational: t('All systems operational'), degraded: t('Some systems are experiencing issues'), outage: t('Some systems are down') }
  const ico: Record<string, string> = { operational: 'ok', degraded: 'warn', outage: 'down' }
  const cls = (l: number) => (l >= 3 ? 'out' : l === 2 ? 'deg' : l === 1 ? 'info' : 'ok')
  const lbl = (l: number) => (l >= 3 ? t('Major outage') : l === 2 ? t('Degraded') : l === 1 ? t('Informational') : t('Operational'))
  const bad = d.health.filter((h) => h.level >= 2).length
  const badText = bad ? (bad === 1 ? t('%d day with an incident in the last 90 days', bad) : t('%d days with incidents in the last 90 days', bad)) : t('No incidents in the last 90 days')
  const cnt = { operational: 0, degraded: 0, outage: 0 } as Record<string, number>
  const shown: Service[] = []; const more: Service[] = []
  let okSeen = 0
  for (const s of d.services) {
    cnt[s.state] = (cnt[s.state] ?? 0) + 1
    if (s.state !== 'operational' || ++okSeen <= 6) shown.push(s); else more.push(s)
  }
  const svc = (s: Service) => (
    <details key={s.id} className="svc">
      <summary><span className={`svc-dot state-${s.state}`} /><span className="svc-name">{s.name}</span><span className={`svc-state state-${s.state}`}>{s.stateLabel}</span><Icon n="chev" /></summary>
      <div className="svc-body">
        {s.description && <p>{s.description}</p>}
        {s.issues.map((m) => <p key={m.id}><Link to={`status.php?id=${m.id}`}>{m.title}</Link> <span className={`status-badge stage-${m.stage}`}>{m.stageLabel}</span></p>)}
        {!s.description && !s.issues.length && <p className="status-empty">{t('No known issues.')}</p>}
      </div>
    </details>
  )
  const rangeLink = (r: string, label: string) => <Link key={r} to={`status.php?range=${r}#history`} className={d.range === r ? 'on' : ''}>{label}</Link>
  return (
    <div className="status-page">
      {banner}
      <div className={`status-strip state-${d.overall}`} role="status">
        <span className="strip-state"><Icon n={ico[d.overall]} /> {short[d.overall]}</span>
        {d.updated && <span className="strip-time">{t('Last updated %s', ago(d.ago))}</span>}
        <a className="strip-link" href="#services">{t('View details')} <Icon n="arrow" /></a>
      </div>
      <div className="status-hero">
        <div className={`hero-icon state-${d.overall}`}><Icon n={ico[d.overall]} /></div>
        <div className="hero-text">
          <h1 className={`state-${d.overall}`}>{title[d.overall]}</h1>
          {d.updated && <p>{t('Last updated %s', ago(d.ago))}</p>}
        </div>
        <a className="hero-subscribe" href="#subscribe" onClick={(e) => { e.preventDefault(); dlg.current?.showModal() }}><Icon n="bell" /> {t('Subscribe to Updates')}</a>
      </div>
      <h2 className="status-h2">{t('90-Day Status Timeline')}</h2>
      <div className="status-card">
        <div className="bar-ends"><span>{t('Today')}</span><span>{t('90 days ago')}</span></div>
        <div className="status-bars" role="img" aria-label={badText}>{d.health.map((h) => <span key={h.day} className={`bar ${cls(h.level)}`} title={`${h.day} · ${lbl(h.level)}`} />)}</div>
        <ul className="bar-legend"><li><span className="bar ok" /> {t('Operational')}</li><li><span className="bar deg" /> {t('Degraded')}</li><li><span className="bar out" /> {t('Major outage')}</li></ul>
        <p className="bar-summary">{badText}</p>
      </div>
      <div className={`status-cols${d.services.length > 8 ? ' many' : ''}`}>
        <div className="status-col-main">
          <h2 className="status-h2 sr-only-sm">{t('Active incidents')}</h2>
          <div className={`status-card${d.active.length ? '' : ' empty-ok'}`}>
            {d.active.length
              ? d.active.map((i) => <IssueRow key={i.id} i={i} />)
              : <div className="no-incidents"><div className="hero-icon state-operational small"><Icon n="ok" /></div><strong>{t('No active incidents')}</strong><span>{t('All services are operating normally.')}</span></div>}
          </div>
        </div>
        <div className="status-col-side" id="services">
          <h2 className="status-h2">{t('System Status')}</h2>
          {!d.services.length && <div className="status-card"><p className="status-empty">{t('No services are listed yet.')}</p></div>}
          {d.services.length > 8 && <p className="svc-summary">{d.services.length === 1 ? t('%d system', 1) : t('%d systems', d.services.length)} &middot; {t('%1$d operational', cnt.operational)}{d.services.length - cnt.operational > 0 ? ` · ${t('%1$d with issues', d.services.length - cnt.operational)}` : ''}</p>}
          {shown.map(svc)}
          {more.length > 0 && (
            <details className="svc-more">
              <summary><span className="when-closed">{more.length === 1 ? t('Show %d more system', 1) : t('Show %d more systems', more.length)}</span><span className="when-open">{t('Show fewer')}</span></summary>
              {more.map(svc)}
            </details>
          )}
        </div>
      </div>
      <div className="status-history-head" id="history">
        <h2 className="status-h2">{t('Incident History')}</h2>
        <nav className="seg" aria-label={t('Time range')}>{[rangeLink('7', t('7 days')), rangeLink('30', t('30 days')), rangeLink('all', t('All'))]}</nav>
      </div>
      <div className="status-card">
        {d.history.map((i) => <IssueRow key={i.id} i={i} resolved />)}
        {!d.history.length && <p className="status-empty">{t('No resolved incidents in this period.')}</p>}
      </div>
      <dialog ref={dlg} id="subscribe-dialog" className="status-dialog" aria-labelledby="sub-title" onClick={(e) => { if (e.target === dlg.current) dlg.current?.close() }}>
        <div className="dlg-inner" id="subscribe">
          <div className="dlg-head"><h2 id="sub-title">{t('Subscribe to updates')}</h2><button type="button" className="dlg-close" aria-label={t('Close')} onClick={() => dlg.current?.close()}>&times;</button></div>
          <p className="dlg-sub">{t('We will email you when something changes. You confirm your address first, and every message has an unsubscribe link.')}</p>
          <Subscribe issue={0} services={d.serviceChoices} error={subError} setError={setSubError} onDone={done} />
        </div>
      </dialog>
    </div>
  )
}
