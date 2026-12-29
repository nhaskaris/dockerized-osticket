import { useEffect, useState } from 'react'
import { AuthError, dashExportUrl, fetchDashboard, type Dash, type DashMetrics } from './api'
import { t, locale } from './i18n'

const dur = (s: number | null) => {
  if (s === null) return '–'
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`
}

function Spark({ values }: { values: number[] }) {
  const w = 120, h = 36, n = values.length
  if (n < 2) return <svg className="spark" viewBox={`0 0 ${w} ${h}`} aria-hidden="true"><line x1="0" y1={h - 2} x2={w} y2={h - 2} /></svg>
  const max = Math.max(1, ...values)
  const pts = values.map((v, i) => `${(i * (w - 2)) / (n - 1) + 1},${h - 3 - (v / max) * (h - 8)}`).join(' ')
  return <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true"><polyline points={pts} pathLength="1" /></svg>
}

// change against the previous period; lowerBetter flips good and bad
function Delta({ now, before, lowerBetter, points }: { now: number | null; before: number | null; lowerBetter: boolean; points?: boolean }) {
  if (now === null || before === null || (before === 0 && !points)) return <span className="kpi-delta flat">–</span>
  const d = points ? now - before : (100 * (now - before)) / before
  const unit = points ? ' ' + t('pts') : '%'
  if (Math.abs(d) < 0.05) return <span className="kpi-delta flat">0{unit}</span>
  const good = d < 0 === lowerBetter
  return <span className={'kpi-delta ' + (good ? 'good' : 'bad')}>{d > 0 ? '↑' : '↓'} {Math.round(Math.abs(d) * 10) / 10}{unit}</span>
}

function Bars({ rows, empty }: { rows: { name: string; n: number; cls: string; n2?: number }[]; empty: string }) {
  const max = Math.max(1, ...rows.map((r) => r.n + (r.n2 ?? 0)))
  if (!rows.length) return <p className="dash-sub">{empty}</p>
  return <>{rows.map((r, i) => (
    <div className="hbar" key={i} title={r.n2 === undefined ? `${r.name}: ${r.n}` : `${r.name}: ${r.n} + ${r.n2}`}><span className="hb-name">{r.name}</span>
      <span className="hb-track"><span className={'hb-fill ' + r.cls} style={{ width: `${Math.round((100 * r.n) / max)}%` }} />{r.n2 !== undefined && <span className="hb-fill st-closed" style={{ width: `${Math.round((100 * r.n2) / max)}%` }} />}</span>
      <span className="hb-val">{r.n + (r.n2 ?? 0)}</span></div>
  ))}</>
}

// shown when the page opens, as solid lines; the other kinds are dashed and one click away
const MAIN: Record<string, string> = { created: '#d97706', closed: '#16a34a', reopened: '#7c3aed', assigned: '#3b62d6', overdue: '#dc2626' }
const COLORS = ['#0891b2', '#db2777', '#64748b', '#a16207', '#0f766e', '#9d174d', '#6366f1', '#65a30d', '#ea580c']

function LineChart({ plot }: { plot: Dash['plot'] }) {
  const [picked, setPicked] = useState<string[] | null>(null)
  const [focus, setFocus] = useState('')
  const [at, setAt] = useState<number | null>(null)
  const all = Object.keys(plot.series)
  const total = (k: string) => plot.series[k].reduce((sum, v) => sum + v, 0)
  const names = all.filter((k) => total(k) > 0)
  const main = names.filter((k) => k.toLowerCase() in MAIN)
  const on = picked ?? (main.length ? main : names)
  const shown = names.filter((k) => on.includes(k))
  // the colour and line style belong to the kind, whatever else is showing
  const others = all.filter((k) => !(k.toLowerCase() in MAIN))
  const color = (k: string) => MAIN[k.toLowerCase()] ?? COLORS[others.indexOf(k) % COLORS.length]
  const dashed = (k: string) => !(k.toLowerCase() in MAIN)
  const narrow = window.matchMedia('(max-width: 760px)').matches
  // a narrower drawing on phones, so it is not shrunk to a sliver
  const W = narrow ? 420 : 900, H = 280, L = 36, B = 28, T = 10, R = 10
  const n = plot.times.length
  const max = 4 * Math.ceil(Math.max(1, ...shown.flatMap((k) => plot.series[k])) / 4)
  const x = (i: number) => L + (n < 2 ? (W - L - R) / 2 : (i * (W - L - R)) / (n - 1))
  const y = (v: number) => T + (H - T - B) * (1 - v / max)
  const date = (ts: number) => new Date(ts * 1000).toLocaleDateString(locale(), { month: 'short', day: 'numeric' })
  if (!n || !names.length) return <p className="dash-sub">{t('No activity in this period.')}</p>
  const step = Math.max(1, Math.ceil(n / (narrow ? 4 : 8)))
  const day = at === null ? null : Math.min(at, n - 1)
  const move = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const i = Math.round((((e.clientX - box.left) / box.width) * W - L) / ((W - L - R) / Math.max(1, n - 1)))
    setAt(Math.max(0, Math.min(n - 1, i)))
  }
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      setAt(Math.max(0, Math.min(n - 1, (day ?? n) + (e.key === 'ArrowLeft' ? -1 : 1))))
    } else if (e.key === 'Escape') setAt(null)
  }
  return (
    <div>
      <div className="chart-legend">
        {names.map((k) => (
          <button type="button" key={k} className={'btn' + (on.includes(k) ? ' on' : '')} aria-pressed={on.includes(k)}
            onClick={() => setPicked(on.includes(k) ? on.filter((o) => o !== k) : [...on, k])}
            onMouseEnter={() => setFocus(k)} onMouseLeave={() => setFocus('')} onFocus={() => setFocus(k)} onBlur={() => setFocus('')}>
            <span className={'key' + (dashed(k) ? ' dashed' : '')} style={{ color: color(k) }} /> {k} <b>{total(k)}</b>
          </button>))}
        <span className="chart-bulk">
          <button type="button" className="btn" onClick={() => setPicked(names)}>{t('All')}</button>
          <button type="button" className="btn" onClick={() => setPicked([])}>{t('None')}</button>
        </span>
      </div>
      <div className="chart-area" tabIndex={0} onKeyDown={keys} onBlur={() => setAt(null)}>
        <svg className="linechart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t('Ticket Activity')}
          onPointerMove={move} onPointerDown={move} onPointerLeave={(e) => { if (e.pointerType === 'mouse') setAt(null) }}>
          {[0, 0.25, 0.5, 0.75, 1].map((f) => <g key={f}><line x1={L} x2={W - R} y1={y(max * f)} y2={y(max * f)} className="grid" /><text x={L - 6} y={y(max * f) + 4} textAnchor="end">{max * f}</text></g>)}
          {plot.times.map((ts, i) => i % step === 0 && <text key={ts} x={x(i)} y={H - 8} textAnchor={x(i) > W - 40 ? 'end' : 'middle'}>{date(ts)}</text>)}
          {day !== null && <line className="guide" x1={x(day)} x2={x(day)} y1={T} y2={H - B} />}
          {names.map((k) => (
            <g key={k} className={'series' + (!on.includes(k) ? ' off' : focus && focus !== k && on.includes(focus) ? ' dim' : focus === k ? ' focus' : '')}
              stroke={color(k)} fill={color(k)}>
              {on.includes(k) && <>
                <polyline fill="none" strokeDasharray={dashed(k) ? '7 4' : undefined} points={plot.series[k].map((v, j) => `${x(j)},${y(v)}`).join(' ')} />
                {plot.series[k].map((v, j) => <circle key={j} cx={x(j)} cy={y(v)} r={j === day ? 5 : 3} />)}
              </>}
            </g>))}
        </svg>
        {day !== null && shown.length > 0 && (
          <div className={'chart-tip' + (x(day) > W / 2 ? ' flip' : '')} style={{ left: `${(x(day) / W) * 100}%` }} role="status">
            <strong>{date(plot.times[day])}</strong>
            {[...shown].sort((a, b) => plot.series[b][day] - plot.series[a][day]).filter((k) => plot.series[k][day] > 0).map((k) => (
              <span key={k}><span className={'key' + (dashed(k) ? ' dashed' : '')} style={{ color: color(k) }} /> {k} <b>{plot.series[k][day]}</b></span>))}
            {shown.every((k) => !plot.series[k][day]) && <span>0</span>}
          </div>
        )}
      </div>
    </div>
  )
}

function DashSkeleton() {
  const kpi = (i: number) => <div className="dash-kpi sk-kpi" key={i}><span className="sk sk-line w40" /><span className="sk sk-big" /><span className="sk sk-line w60" /></div>
  const card = (i: number, rows: number) => (
    <div className="dash-card" key={i}><span className="sk sk-line w40 sk-title" />{Array.from({ length: rows }, (_, r) => <span className="sk sk-line" style={{ width: `${90 - r * 14}%` }} key={r} />)}</div>
  )
  return (
    <div className="dash-skel" role="status" aria-busy="true" aria-label={t('Loading…')}>
      <div className="dash-form"><span className="sk sk-line w30" /><span className="sk sk-line w20" /></div>
      <div className="dash-kpis">{[0, 1, 2, 3].map(kpi)}</div>
      <div className="dash-kpis">{[4, 5, 6, 7].map(kpi)}</div>
      <div className="dash-grid2">{[0, 1, 2, 3].map((i) => card(i, 4))}</div>
      <div className="dash-card"><span className="sk sk-line w30 sk-title" /><span className="sk sk-chart" /></div>
    </div>
  )
}

export function Dashboard() {
  const [start, setStart] = useState('')
  const [period, setPeriod] = useState('now')
  const [range, setRange] = useState(30)
  const [applied, setApplied] = useState({ start: '', period: 'now' })
  const [d, setD] = useState<Dash | null>(null)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState(0)
  useEffect(() => {
    let live = true
    fetchDashboard({ ...applied, range }).then((r) => { if (!live) return; setD(r); setErr(''); setStart(r.start); setPeriod(r.period) })
      .catch((e) => { if (e instanceof AuthError) location.href = '/scp/login.php'; else if (live) setErr(e instanceof Error ? e.message : t('Something went wrong')) })
    return () => { live = false }
  }, [applied, range])
  const m = (c: DashMetrics, p: DashMetrics) => ({ c, p })
  const { c: cur, p: prev } = d ? m(d.cur, d.prev) : { c: null as DashMetrics | null, p: null as DashMetrics | null }
  return (
    <div className="users dash">
      <div className="usershead"><h1>{t('Agent Dashboard')}</h1></div>
      {err && <div className="state err" role="alert">{err}</div>}
      {!d && !err && <DashSkeleton />}
      {d && cur && prev && (
        <>
          <form className="dash-form" onSubmit={(e) => { e.preventDefault(); setApplied({ start, period }) }}>
            <label>{t('Report timeframe')}: <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
            <label>{t('period')}: <select value={period} onChange={(e) => setPeriod(e.target.value)}>{d.periods.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}</select></label>
            <button type="submit" className="send">{t('Refresh')}</button>
          </form>
          <div className="dash-kpis">
            {d.kpis.map((k) => (
              <div key={k.key} className={'dash-kpi ' + ({ created: 'kpi-blue', closed: 'kpi-green', overdue: 'kpi-red', reopened: 'kpi-amber' }[k.key] ?? '')}>
                <div className="kpi-label">{k.label}</div>
                <div className="kpi-row"><div className="kpi-value">{k.total}</div><Spark values={k.values} /></div>
                <div className="kpi-sub">{t('%d on the last day', k.last)}</div>
              </div>))}
          </div>
          <div className="dash-rangebar">
            <span>{t('Performance over')}</span>
            <nav className="dash-seg" aria-label={t('Time range')}>
              {[7, 30, 90].map((r) => <button type="button" key={r} className={range === r ? 'on' : ''} aria-pressed={range === r} onClick={() => setRange(r)}>{t('%d days', r)}</button>)}
            </nav>
            <span className="dash-note">{t('Compared with the previous period of the same length.')}</span>
          </div>
          <div className="dash-kpis">
            <div className="dash-kpi kpi-blue"><div className="kpi-label">{t('Avg first response')}</div><div className="kpi-row"><div className="kpi-value">{dur(cur.resp)}</div></div><div className="kpi-sub"><Delta now={cur.resp} before={prev.resp} lowerBetter /> {t('vs previous')}</div></div>
            <div className="dash-kpi kpi-green"><div className="kpi-label">{t('SLA compliance')}</div><div className="kpi-row"><div className="kpi-value">{cur.sla === null ? '–' : cur.sla + '%'}</div></div><div className="kpi-sub"><Delta now={cur.sla} before={prev.sla} lowerBetter={false} points /> {t('of %d tickets with a due date', cur.sla_total)}</div></div>
            <div className="dash-kpi kpi-amber"><div className="kpi-label">{t('Reopen rate')}</div><div className="kpi-row"><div className="kpi-value">{cur.reopen === null ? '–' : cur.reopen + '%'}</div></div><div className="kpi-sub"><Delta now={cur.reopen} before={prev.reopen} lowerBetter points /> {t('of closed tickets')}</div></div>
            <div className="dash-kpi kpi-blue"><div className="kpi-label">{t('Tickets created')}</div><div className="kpi-row"><div className="kpi-value">{cur.created}</div></div><div className="kpi-sub"><Delta now={cur.created} before={prev.created} lowerBetter={false} /> {t('%d closed', cur.closed)}</div></div>
          </div>
          <div className="dash-grid2">
            <div className="dash-card"><h2>{t('Tickets by status')}</h2><Bars empty={t('No tickets yet.')} rows={d.statuses.map((s) => ({ name: s.name, n: s.n, cls: 'st-' + s.state }))} /></div>
            <div className="dash-card"><h2>{t('Tickets by channel')}</h2><Bars empty={t('No tickets created in the last %d days.', d.range)} rows={d.sources.map((s) => ({ name: s.name, n: s.n, cls: 'st-open' }))} /></div>
            <div className="dash-card"><h2>{t('SLA breaches by weekday')}</h2>
              <div className="vbars" role="img" aria-label={d.weekday.map(([n, v]) => `${n} ${v}`).join(', ')}>
                {d.weekday.map(([n, v]) => { const mx = Math.max(1, ...d.weekday.map((w) => w[1])); return <div className="vb" key={n} title={`${n}: ${v}`}><span className="vb-val">{v}</span><span className="vb-bar" style={{ height: v ? `${Math.max(4, Math.round((70 * v) / mx))}%` : 0 }} /><span className="vb-lbl">{n}</span></div> })}
              </div>
              <p className="dash-sub">{t('Overdue events in the last %d days.', d.range)}</p>
            </div>
            <div className="dash-card"><h2>{t('Workload per agent')}</h2>
              <div className="dash-scroll"><Bars empty="" rows={d.agents.map((a) => ({ name: a.name, n: a.open, n2: a.closed, cls: 'st-open' }))} /></div>
              <p className="dash-sub"><span className="key st-open" /> {t('Open now')} &nbsp; <span className="key st-closed" /> {t('Closed in last %d days', d.range)}</p>
            </div>
          </div>
          <div className="dash-card"><h2>{t('Agent performance')}</h2>
            <div className="dash-tablewrap"><table className="dash-agents">
              <thead><tr><th>{t('Agent')}</th><th>{t('Open now')}</th><th>{t('Closed')}</th><th>{t('Replies')}</th><th>{t('Avg first response')}</th></tr></thead>
              <tbody>{d.agents.map((a) => <tr key={a.name}><th scope="row">{a.name}</th><td>{a.open}</td><td>{a.closed}</td><td>{a.replies}</td><td>{dur(a.resp)}</td></tr>)}</tbody>
            </table></div>
            <p className="dash-sub">{t('Customer satisfaction (CSAT) is not collected by osTicket, so it is not shown.')}</p>
          </div>
          <div className="dash-card"><h2>{t('Ticket Activity')}</h2><LineChart plot={d.plot} /></div>
          <div className="dash-card">
            <div className="dash-head"><h2>{t('Statistics')}</h2>
              {d.groups[tab] && <a className="btn" href={dashExportUrl(d.groups[tab].key, d.start, d.period)}>⬇ {t('Export')}</a>}</div>
            <p className="dash-sub">{t('Statistics of tickets organized by department, help topic, and agent.')} <b>{t('Range: ')}</b>{d.span}</p>
            <div className="row" role="tablist">{d.groups.map((g, i) => <button type="button" role="tab" key={g.key} aria-selected={tab === i} className={'btn' + (tab === i ? ' on' : '')} onClick={() => setTab(i)}>{g.label}</button>)}</div>
            {d.groups[tab] && (
              <div className="dash-tablewrap"><table className="dash-agents">
                <thead><tr>{d.groups[tab].columns.map((c, j) => <th key={j}>{c}</th>)}</tr></thead>
                <tbody>{d.groups[tab].rows.map((r, i) => <tr key={i}>{r.map((c, j) => j === 0 ? <th scope="row" key={j}>{c}</th> : <td key={j}>{c}</td>)}</tr>)}</tbody>
              </table></div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
