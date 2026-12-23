import { useState } from 'react'
import { Dialog } from './Actions'
import { adminGet, auditExportUrl } from './api'
import { Loading, useLoad } from './Admin'
import { t } from './i18n'

/* The audit logs of the "Help Desk Audit" plugin: everything that happened, or what happened to one ticket, agent or user. */
type Part = { t: string; b?: boolean; href?: string }
type Row = { id: number; parts: Part[]; time: string; ip: string }
type Data = {
  rows: Row[]; total: number; page: number; pages: number; order: 'ASC' | 'DESC'; notice: string
  types: { id: string; name: string }[]; states: { id: string; name: string }[]; type: string; state: string
}
export type AuditScope = { scope: 'ticket' | 'staff' | 'user'; id: number }

// the links in an entry lead to classic page names, which forward to the React screens
const link = (h: string) => (h.startsWith('#') ? h : h.startsWith('tickets.php') ? '#/' + h.replace(/^tickets\.php\?id=/, 'ticket/') : '/scp/' + h)

function Entry({ parts }: { parts: Part[] }) {
  return <>{parts.map((p, i) => { const x = p.b ? <strong key={i}>{p.t}</strong> : <span key={i}>{p.t}</span>; return p.href ? <a key={i} href={link(p.href)}>{x}</a> : x })}</>
}

function Table({ d, order, onOrder, onPage }: { d: Data; order: string; onOrder: () => void; onPage: (p: number) => void }) {
  return (
    <>
      <table className="utable">
        <thead><tr><th>{t('Description')}</th><th><button type="button" className="btn" onClick={onOrder} aria-label={t('Sort by %s', t('Timestamp'))}>{t('Timestamp')} {order === 'ASC' ? '▲' : '▼'}</button></th><th>{t('IP Address')}</th></tr></thead>
        <tbody>
          {d.rows.map((r) => <tr key={r.id}><td><Entry parts={r.parts} /></td><td>{r.time}</td><td>{r.ip}</td></tr>)}
          {!d.rows.length && <tr><td colSpan={3} className="muted">{t('No Audits found')}</td></tr>}
        </tbody>
      </table>
      {d.pages > 1 && (
        <div className="pager">
          <button type="button" className="btn" disabled={d.page <= 1} onClick={() => onPage(d.page - 1)}>‹</button>
          <span> {t('Page')} {d.page} / {d.pages} </span>
          <button type="button" className="btn" disabled={d.page >= d.pages} onClick={() => onPage(d.page + 1)}>›</button>
        </div>)}
    </>
  )
}

export function AuditLogs() {
  const [p, setP] = useState<Record<string, string>>({ page: '1', order: 'DESC' })
  const { data, error } = useLoad<Data>(() => adminGet<Data>('adminaudits', { type: p.type, state: p.state, startDate: p.startDate, endDate: p.endDate, order: p.order, p: p.page }), [JSON.stringify(p)])
  const set = (k: string, v: string) => setP((c) => ({ ...c, [k]: v, ...(k === 'page' ? {} : { page: '1' }) }))
  if (!data) return <Loading error={error} />
  const href = auditExportUrl({ type: data.type, state: data.state, order: p.order ?? 'DESC', ...(p.startDate ? { startDate: p.startDate } : {}), ...(p.endDate ? { endDate: p.endDate } : {}) })
  return (
    <div className="users admin">
      <div className="usershead"><h1>{t('Audit Logs')}<span className="count">{data.total}</span></h1><a className="btn" href={href}>{t('Export')}</a></div>
      {data.notice && <p className="warn" role="status">{data.notice}</p>}
      <div className="row">
        <label>{t('Between')}: <input type="date" aria-label={t('From')} value={p.startDate ?? ''} onChange={(e) => set('startDate', e.target.value)} /> <input type="date" aria-label={t('To')} value={p.endDate ?? ''} onChange={(e) => set('endDate', e.target.value)} /></label>
        <label>{t('Type')}: <select value={data.type} onChange={(e) => set('type', e.target.value)}>{data.types.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
        <label>{t('Events')}: <select value={data.state} onChange={(e) => set('state', e.target.value)}>{data.states.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
      </div>
      <Table d={data} order={data.order} onOrder={() => set('order', data.order === 'DESC' ? 'ASC' : 'DESC')} onPage={(n) => set('page', String(n))} />
    </div>
  )
}

/* one ticket's, agent's or user's history, in a dialog */
export function AuditDialog({ scope, id, title, onClose }: AuditScope & { title: string; onClose: () => void }) {
  const [page, setPage] = useState(1)
  const [order, setOrder] = useState<'ASC' | 'DESC'>('DESC')
  const { data, error } = useLoad<Data>(() => adminGet<Data>('adminaudits', { scope, id, p: page, order }), [scope, id, page, order])
  return (
    <Dialog title={title} onClose={onClose}>
      {!data ? <Loading error={error} /> : <Table d={data} order={order} onOrder={() => { setOrder(order === 'DESC' ? 'ASC' : 'DESC'); setPage(1) }} onPage={setPage} />}
      <div className="dfoot">
        <a className="btn" href={auditExportUrl({ scope, id: String(id) })}>{t('Export')}</a>
        <button type="button" className="btn" onClick={onClose}>{t('Close')}</button>
      </div>
    </Dialog>
  )
}
