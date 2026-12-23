import { FormsDialog } from './RecordForms'
import { useEffect, useRef, useState } from 'react'
import { canManageForms, actOnTicket, announceChange, fetchDepts, ticketPrintUrl, ticketZipUrl, AuthError, type ActPayload, type Ticket } from './api'
import { AuditDialog } from './Audit'
import { t } from './i18n'
import { ReferDialog } from './TicketTools'

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [onClose])
  return (
    <div className="modal" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title}>
        <h2>{title}</h2>
        {children}
      </div>
    </div>
  )
}

export default function Actions({ tk, onChange }: { tk: Ticket; onChange: (patch: Partial<Ticket>) => void }) {
  const [menu, setMenu] = useState(false)
  const [dialog, setDialog] = useState<'transfer' | 'refer' | 'delete' | null>(null)
  const [audit, setAudit] = useState(false)
  const [forms, setForms] = useState(false)
  const [depts, setDepts] = useState<{ id: number; name: string }[]>([])
  const [deptId, setDeptId] = useState(0)
  const [comments, setComments] = useState('')
  const [refer, setRefer] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menu) return
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setMenu(false) }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [menu])

  async function run(payload: Omit<ActPayload, 'id'>) {
    setBusy(true)
    setError('')
    try {
      const r = await actOnTicket(tk.csrf, { id: tk.id, ...payload })
      announceChange()
      if (r.deleted) { location.hash = '#/'; return }
      const { deleted: _d, ...patch } = r
      void _d
      onChange({ ...patch, department: r.department ?? tk.department, answered: payload.action === 'answered' ? true : payload.action === 'unanswered' ? false : tk.answered } as Partial<Ticket>)
      setDialog(null)
      setComments('')
    } catch (e) {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setError(e instanceof Error ? e.message : t('Something went wrong'))
    } finally {
      setBusy(false)
    }
  }

  function openTransfer() {
    setMenu(false)
    setError('')
    setDialog('transfer')
    fetchDepts().then((d) => { setDepts(d); setDeptId((cur) => cur || d.find((x) => x.name !== tk.department)?.id || 0) }).catch(() => {})
  }

  const can = tk.can
  return (
    <div className="menu actions-menu" ref={root}>
      <button type="button" className="btn" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>{t('Actions')} ▾</button>
      {menu && (
        <div className="pop" role="menu">
          {can.transfer && <button role="menuitem" onClick={openTransfer}>{t('Transfer')}…</button>}
          {can.refer && <button role="menuitem" onClick={() => { setMenu(false); setDialog('refer') }}>{t('Refer')}…</button>}
          {(can.answer ?? can.reply) && (tk.answered
            ? <button role="menuitem" onClick={() => { setMenu(false); run({ action: 'unanswered' }) }}>{t('Mark as unanswered')}</button>
            : <button role="menuitem" onClick={() => { setMenu(false); run({ action: 'answered' }) }}>{t('Mark as answered')}</button>)}
          <a role="menuitem" href={ticketPrintUrl(tk.id, false)} target="_blank" rel="noopener">{t('Print')}</a>
          <a role="menuitem" href={ticketPrintUrl(tk.id, true)} target="_blank" rel="noopener">{t('Print with internal notes')}</a>
          <a role="menuitem" href={ticketZipUrl(tk.id)} target="_blank" rel="noopener">{t('Download as ZIP')}</a>
          {can.edit && canManageForms() && <button role="menuitem" onClick={() => { setMenu(false); setForms(true) }}>{t('Manage Forms')}…</button>}
          {tk.audit && <button role="menuitem" onClick={() => { setMenu(false); setAudit(true) }}>{t('View Audit Log')}</button>}
          {can.delete && <button role="menuitem" className="danger" onClick={() => { setMenu(false); setError(''); setDialog('delete') }}>{t('Delete Ticket')}…</button>}
        </div>
      )}
      {error && !dialog && <div className="state err" role="alert">{error}</div>}
      {forms && <FormsDialog kind="tickets" id={tk.id} onClose={() => setForms(false)} onSaved={() => { announceChange(); location.reload() }} />}
      {audit && <AuditDialog scope="ticket" id={tk.id} title={t('Ticket History')} onClose={() => setAudit(false)} />}

      {dialog === 'transfer' && (
        <Dialog title={t('Transfer')} onClose={() => setDialog(null)}>
          <label className="dfield">
            <span>{t('Department')}</span>
            <select value={deptId} onChange={(e) => setDeptId(Number(e.target.value))}>
              {depts.map((d) => <option key={d.id} value={d.id}>{d.name}{d.name === tk.department ? ' (' + t('current') + ')' : ''}</option>)}
            </select>
          </label>
          <label className="dfield">
            <span>{t('Optional reason for the transfer')}</span>
            <textarea rows={4} value={comments} onChange={(e) => setComments(e.target.value)} />
          </label>
          <label className="dcheck"><input type="checkbox" checked={refer} onChange={(e) => setRefer(e.target.checked)} /> {t('Maintain referral access to current department')}</label>
          {error && <div className="state err" role="alert">{error}</div>}
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDialog(null)}>{t('Cancel')}</button>
            <button type="button" className="send" disabled={busy || !deptId} onClick={() => run({ action: 'transfer', deptId, comments, refer })}>{busy ? t('Working…') : t('Transfer')}</button>
          </div>
        </Dialog>
      )}

      {dialog === 'refer' && <ReferDialog tk={tk} onClose={() => setDialog(null)} />}

      {dialog === 'delete' && (
        <Dialog title={t('Delete Ticket')} onClose={() => setDialog(null)}>
          <p>{t('Are you sure you want to DELETE ticket #%s? This cannot be undone.', tk.number)}</p>
          {error && <div className="state err" role="alert">{error}</div>}
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDialog(null)}>{t('Cancel')}</button>
            <button type="button" className="send danger" disabled={busy} onClick={() => run({ action: 'delete' })}>{busy ? t('Working…') : t('Delete Ticket')}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
