import Ldap from './Ldap'
import SignOn from './SignOn'
import Plugins from './Plugins'
import { ManageForm, ManageList, type Sub } from './Manage'
import { QueueEditor } from './QueueEdit'
import { AuditLogs } from './Audit'
import { Assets } from './Assets'
import { AgentList, AgentPage, DeptList, DeptPage, LogList, RoleList, RolePage, SystemInfo, TeamList, TeamPage } from './Admin'
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import NewTicket from './NewTicket'
import Users from './Users'
import UserPage from './UserPage'
import { OrgList, OrgPage } from './Orgs'
import TaskList from './TaskList'
import { CannedList, Categories, FaqEdit, FaqView, KbBrowse } from './Kb'
import { Dashboard } from './Dashboard'
import { IssueForm, IssueListPage, IssuePage, Services } from './Issues'
import { getPref, setPref } from './theme'
import { Directory, MyProfile } from './Profile'
import AdvSearch from './AdvSearch'
import { Dialog } from './Actions'
import { django, signOut } from './django'
import { AuthError, bulkChange, ticketsExportUrl, fetchCounts, fetchOptions, fetchQueueData, deleteSearch, saveSearch, type Adv, type SavedSearch, fetchShell, fetchTickets, type Options, type QueueNode, type Shell, type Row, type TicketList } from './api'
import { t, tn } from './i18n'
import TicketPage from './TicketPage'
import { BulkMore } from './TicketTools'
import { SkCards } from './Skeleton'

export function applyTheme(set?: string) {
  if (set) setPref('st-theme', set)
}


/* ---- routes: #/  ·  #/queue/3  ·  #/queue/3/ticket/14  ·  #/ticket/14 ---- */
type Route = { queue?: number; ticket?: number; full?: number; search?: string; create?: boolean; from?: number; forUser?: number; users?: boolean; user?: number; orgs?: boolean; org?: number; adv?: string; tasks?: boolean; tq?: string; task?: number; dash?: boolean; dir?: boolean; issues?: { view: 'list' | 'new' | 'services' | 'one' | 'edit'; id?: number }; profile?: boolean; admin?: { kind: 'agents' | 'teams' | 'roles' | 'departments' | 'manage' | 'logs' | 'system' | 'audits' | 'assets'; res?: string; id?: number; isNew?: boolean; sub?: Sub; clone?: number; parent?: number; slug?: string }; kb?: { view: 'browse' | 'faq' | 'faqedit' | 'faqnew' | 'cats' | 'canned'; id?: number } }
function adminScreen(a: NonNullable<Route['admin']>) {
  if (a.kind === 'manage' && a.res === 'queueedit') return <QueueEditor key={'q' + (a.id ?? 'new') + (a.parent ?? '') + (a.clone ?? '')} id={a.id} parent={a.parent} clone={a.clone} />
  if (a.kind === 'manage' && a.res === 'ldap') return <Ldap />
  if (a.kind === 'manage' && a.res === 'signon') return <SignOn />
  if (a.kind === 'manage' && a.res === 'plugin') return <Plugins key={'p' + (a.slug ?? '')} id={a.slug} />
  if (a.kind === 'manage') { const k = 'm' + a.res + (a.id ?? (a.isNew ? 'new' : '')); return a.isNew || a.id || a.res === 'emailtest' || a.res?.startsWith('set') ? <ManageForm res={a.res!} id={a.id} sub={a.sub} clone={a.clone} key={k + (a.sub ? a.sub.kind + a.sub.n + (a.sub.code ?? '') : '') + (a.clone ?? '')} /> : <ManageList res={a.res!} key={k} /> }
  if (a.kind === 'logs') return <LogList />
  if (a.kind === 'audits') return <AuditLogs />
  if (a.kind === 'assets') return <Assets />
  if (a.kind === 'system') return <SystemInfo />
  const key = a.kind + (a.id ?? (a.isNew ? 'new' : ''))
  if (a.kind === 'teams') return a.isNew ? <TeamPage key={key} /> : a.id ? <TeamPage id={a.id} key={key} /> : <TeamList />
  if (a.kind === 'roles') return a.isNew ? <RolePage key={key} /> : a.id ? <RolePage id={a.id} key={key} /> : <RoleList />
  if (a.kind === 'departments') return a.isNew ? <DeptPage key={key} /> : a.id ? <DeptPage id={a.id} key={key} /> : <DeptList />
  return a.isNew ? <AgentPage key={key} /> : a.id ? <AgentPage id={a.id} key={key} /> : <AgentList />
}
function parse(hash: string): Route {
  const p = hash.replace(/^#\/?/, '').split('/')
  const r: Route = {}
  if (p[0] === 'new') return p[1] === 'user' ? { create: true, forUser: Number(p[2]) || undefined } : { create: true, from: Number(p[1]) || undefined }
  if (p[0] === 'dashboard') return { dash: true }
  if (p[0] === 'full') return { full: Number(p[1]) || undefined }
  if (p[0] === 'issues') {
    const n = Number(p[1]) || undefined
    if (p[1] === 'new') return { issues: { view: 'new' } }
    if (p[1] === 'services') return { issues: { view: 'services' } }
    if (n) return { issues: { view: p[2] === 'edit' ? 'edit' : 'one', id: n } }
    return { issues: { view: 'list' } }
  }
  if (p[0] === 'admin') {
    if (p[1] === 'manage') return { admin: { kind: 'manage', res: p[2] || 'topic', slug: p[2] === 'plugin' ? p[3] : undefined, id: Number(p[3]) || undefined, isNew: p[3] === 'new', sub: p[4] === 'tpl' ? { kind: 'tpl', n: 0, code: p[5] } : p[4] === 'instance' || p[4] === 'entry' || p[4] === 'field' || p[4] === 'item' ? { kind: p[4], n: p[5] === 'new' ? 0 : Number(p[5]) || 0 } : undefined, clone: p[4] === 'clone' ? Number(p[5]) || undefined : undefined, parent: p[4] === 'sub' ? Number(p[5]) || undefined : undefined } }
    const kind = (['agents', 'teams', 'roles', 'departments', 'logs', 'system', 'audits', 'assets'].includes(p[1] ?? '') ? p[1] : 'agents') as 'agents' | 'teams' | 'roles' | 'departments' | 'logs' | 'system' | 'audits' | 'assets'
    return { admin: { kind, id: Number(p[2]) || undefined, isNew: p[2] === 'new' } }
  }
  if (p[0] === 'directory') return { dir: true }
  if (p[0] === 'profile') return { profile: true }
  if (p[0] === 'kb') {
    const n = Number(p[2]) || undefined
    if (p[1] === 'cat') return { kb: { view: 'browse', id: n } }
    if (p[1] === 'faq') return p[2] === 'new' ? { kb: { view: 'faqnew', id: Number(p[3]) || undefined } } : { kb: { view: p[3] === 'edit' ? 'faqedit' : 'faq', id: n } }
    if (p[1] === 'categories') return { kb: { view: 'cats', id: p[2] === undefined ? undefined : n ?? 0 } }
    if (p[1] === 'canned') return { kb: { view: 'canned', id: n } }
    return { kb: { view: 'browse' } }
  }
  if (p[0] === 'tasks') {
    const rest = p.slice(1)
    const tq = ['assigned', 'overdue', 'closed'].includes(rest[0] ?? '') ? rest.shift()! : 'open'
    return { tasks: true, tq, task: rest[0] === 'task' ? Number(rest[1]) || undefined : undefined }
  }
  if (p[0] === 'orgs') return p[1] === 'org' ? { orgs: true, org: Number(p[2]) || undefined } : { orgs: true }
  if (p[0] === 'users') return p[1] === 'user' ? { users: true, user: Number(p[2]) || undefined } : { users: true }
  for (let i = 0; i < p.length; i += 2) {
    if (p[i] === 'queue') r.queue = Number(p[i + 1]) || undefined
    if (p[i] === 'ticket') r.ticket = Number(p[i + 1]) || undefined
    if (p[i] === 'search') r.search = decodeURIComponent(p[i + 1] ?? '') || undefined
    if (p[i] === 'adv') r.adv = decodeURIComponent(p[i + 1] ?? '') || undefined
  }
  return r
}
const link = (r: Route) => {
  const base = r.adv ? `adv/${encodeURIComponent(r.adv)}` : r.search ? `search/${encodeURIComponent(r.search)}` : r.queue ? `queue/${r.queue}` : ''
  return '#/' + base + (base && r.ticket ? '/' : '') + (r.ticket ? `ticket/${r.ticket}` : '')
}
function useRoute(): Route {
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const on = () => setHash(location.hash)
    addEventListener('hashchange', on)
    return () => removeEventListener('hashchange', on)
  }, [])
  return parse(hash)
}

/* ---- small pieces ---- */
function Icon({ d, size = 16 }: { d: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  )
}
const ICONS: Record<string, string> = {
  web: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20',
  email: 'M4 4h16v16H4zM4 6l8 7 8-7',
  phone: 'M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2',
  api: 'M8 6l-6 6 6 6M16 6l6 6-6 6',
  other: 'M12 5v14M5 12h14',
}
const CLOCK = 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM12 7v5l3 2'
const CHAT = 'M21 12a8 8 0 0 1-11.6 7.1L3 21l1.9-5.4A8 8 0 1 1 21 12z'
const CLIP = 'M21 11l-9 9a5 5 0 0 1-7-7l9-9a3 3 0 0 1 4 4l-9 9a1 1 0 0 1-2-2l8-8'
const PLUS = 'M12 5v14M5 12h14'
const SEARCH = 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.3-4.3'

const NAV_ICONS: Record<string, string> = {
  dashboard: 'M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z',
  users: 'M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M23 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8',
  tasks: 'M9 11l3 3L22 4M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11',
  tickets: 'M22 12h-6l-2 3h-4l-2-3H2M5.5 5.1L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.7 4H7.3a2 2 0 0 0-1.8 1.1z',
  kbase: 'M4 19.5A2.5 2.5 0 0 1 6.5 17H20M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z',
  issues: 'M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0zM12 9v4M12 17h.01',
  apps: 'M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z',
  admin: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM12 2v3M12 19v3M4.9 4.9L7 7M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1L7 17M17 7l2.1-2.1',
  settings: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z',
  manage: 'M4 6h16M4 12h16M4 18h16',
  emails: 'M4 4h16v16H4zM4 6l8 7 8-7',
  assets: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12',
  dot: 'M12 12h.01',
}
const SUN = 'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4'
const MOON = 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z'
const DESKTOP = 'M2 4h20v12H2zM8 20h8M12 16v4'
const USER = 'M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8'
const EXPAND = 'M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7'
const LOGOUT = 'M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9'

// the same navy sidebar as the classic panel; "st-rail" (wide | narrow) is shared with it
const MAIL = ['manage:email', 'manage:setemails', 'manage:ban', 'manage:tplset', 'manage:emailtest']
const SET = ['manage:queueedit', 'manage:setpages', 'manage:setsystem', 'manage:settickets', 'manage:webhook', 'manage:settasks', 'manage:setagents', 'manage:setusers', 'manage:setkb', 'manage:ldap', 'manage:signon']
type AdminTab = { key: string; name: string; href: string; icon: string; subs?: [string, string, string][] }
const ADMIN_TABS = (audit = false): AdminTab[] => [
  { key: 'dashboard', name: t('Dashboard'), href: '#/admin/logs', icon: 'dashboard', subs: [['logs', t('System Logs'), '#/admin/logs'], ['system', t('Information'), '#/admin/system'], ...(audit ? [['audits', t('Audit Logs'), '#/admin/audits'] as [string, string, string]] : [])] },
  { key: 'settings', name: t('Settings'), href: '/scp/settings.php', icon: 'settings', subs: [
    ['manage:setpages', t('Company'), '#/admin/manage/setpages'], ['manage:setsystem', t('System'), '#/admin/manage/setsystem'], ['manage:settickets', t('Tickets'), '#/admin/manage/settickets'], ['manage:settasks', t('Tasks'), '#/admin/manage/settasks'],
    ['manage:setagents', t('Agents'), '#/admin/manage/setagents'], ['manage:setusers', t('Users'), '#/admin/manage/setusers'], ['manage:setkb', t('Knowledgebase'), '#/admin/manage/setkb'], ['manage:webhook', t('Webhooks'), '#/admin/manage/webhook'], ['manage:ldap', t('LDAP'), '#/admin/manage/ldap'], ['manage:signon', t('Single sign-on'), '#/admin/manage/signon'],
  ] },
  { key: 'manage', name: t('Manage'), href: '#/admin/manage/topic', icon: 'manage', subs: [
    ['manage:topic', t('Help Topics'), '#/admin/manage/topic'], ['manage:filter', t('Filters'), '#/admin/manage/filter'], ['manage:sla', t('SLA'), '#/admin/manage/sla'],
    ['manage:schedule', t('Schedules'), '#/admin/manage/schedule'], ['manage:apikey', t('API'), '#/admin/manage/apikey'], ['manage:page', t('Pages'), '#/admin/manage/page'],
    ['manage:form', t('Forms'), '#/admin/manage/form'], ['manage:list', t('Lists'), '#/admin/manage/list'], ['manage:sequence', t('Number Sequences'), '#/admin/manage/sequence'], ['manage:plugin', t('Plugins'), '#/admin/manage/plugin'],
  ] },
  { key: 'emails', name: t('Emails'), href: '#/admin/manage/email', icon: 'emails', subs: [
    ['manage:email', t('Emails'), '#/admin/manage/email'], ['manage:setemails', t('Settings'), '#/admin/manage/setemails'], ['manage:ban', t('Banlist'), '#/admin/manage/ban'], ['manage:tplset', t('Templates'), '#/admin/manage/tplset'], ['manage:emailtest', t('Diagnostic'), '#/admin/manage/emailtest'],
  ] },
  { key: 'assets', name: t('Assets'), href: '#/admin/assets', icon: 'assets' },
  { key: 'staff', name: t('Agents'), href: '#/admin/agents', icon: 'users', subs: [
    ['agents', t('Agents'), '#/admin/agents'], ['teams', t('Teams'), '#/admin/teams'], ['roles', t('Roles'), '#/admin/roles'], ['departments', t('Departments'), '#/admin/departments'],
  ] },
]

function Rail({ shell, onTheme, section, sub, admin }: { shell: Shell | null; onTheme: (v: string) => void; section: 'tickets' | 'users' | 'tasks' | 'kbase' | 'dashboard' | 'issues'; admin?: string; sub?: 'users' | 'orgs' | 'faqs' | 'cats' | 'canned' | 'dash' | 'dir' | 'profile' | 'issuelist' | 'services' }) {
  const [wide, setWide] = useState(() => (localStorage.getItem('st-rail') || (innerWidth >= 1181 ? 'wide' : 'narrow')) === 'wide')
  const [menu, setMenu] = useState(false)
  // the choice is kept on the agent's profile; the page reloads so every text comes back in that language
  const onLang = (code: string) => { if (shell) django('PATCH', '/me', { language: code }).then(() => location.reload()).catch(() => undefined) }
  useEffect(() => { document.documentElement.dataset.rail = wide ? 'wide' : 'narrow' }, [wide])
  useEffect(() => {
    if (!menu) return
    const close = (e: MouseEvent) => { if (!(e.target as Element).closest('.nav-user')) setMenu(false) }
    addEventListener('click', close)
    return () => removeEventListener('click', close)
  }, [menu])
  // the narrow menu (and the phone strip) has no room for submenus, so they open beside the icon
  const [fly, setFly] = useState<{ key: string; style: CSSProperties } | null>(null)
  const tapped = useRef(false)
  const openFly = (key: string, el: Element, rows: number) => {
    const phone = innerWidth <= 760
    if (wide && !phone) return
    const r = el.getBoundingClientRect()
    setFly({ key, style: phone
      ? { top: r.bottom, left: Math.max(8, Math.min(r.left, innerWidth - 240)) }
      : { top: Math.max(8, Math.min(r.top, innerHeight - rows * 36 - 56)), insetInlineStart: document.dir === 'rtl' ? innerWidth - r.left : r.right } })
  }
  useEffect(() => {
    if (!fly) return
    const close = () => setFly(null)
    const outside = (e: Event) => { if (!(e.target as Element).closest('.has-fly')) close() }
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    addEventListener('pointerdown', outside); addEventListener('keydown', escape); addEventListener('hashchange', close)
    return () => { removeEventListener('pointerdown', outside); removeEventListener('keydown', escape); removeEventListener('hashchange', close) }
  }, [fly])
  const item = (key: string, on: boolean, name: string, title: string, href: string, icon: string, subs: { key: string; href: string; name: string; on: boolean }[]) => {
    const open = fly?.key === key
    const links = subs.map((x) => <li key={x.key} className={x.on ? 'on' : ''}><a href={x.href} aria-current={x.on ? 'page' : undefined} onClick={() => setFly(null)}><span>{x.name}</span></a></li>)
    return (
      <li key={key} className={(on ? 'active' : '') + (subs.length ? ' has-fly' : '')}
        onMouseEnter={(e) => subs.length && openFly(key, e.currentTarget, subs.length)} onMouseLeave={() => setFly(null)}
        onFocus={(e) => subs.length && openFly(key, e.currentTarget, subs.length)}
        onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setFly(null) }}>
        <a href={href} title={subs.length && !wide ? undefined : title} aria-current={on ? 'page' : undefined}
          onPointerDown={(e) => { tapped.current = e.pointerType === 'touch' && !open && subs.length > 0 && (!wide || innerWidth <= 760) }}
          onClick={(e) => { if (tapped.current) { e.preventDefault(); tapped.current = false; openFly(key, e.currentTarget.parentElement!, subs.length) } }}>
          <Icon d={icon} size={20} /><span>{name}</span>
        </a>
        {on && subs.length > 0 && <ul className="sub">{links}</ul>}
        {open && <div className="rail-fly" style={fly.style}><div><strong>{name}</strong><ul>{links}</ul></div></div>}
      </li>
    )
  }
  const subsOf = (id: string): { key: string; href: string; name: string; on: boolean }[] => {
    const rows: [string, string, string, unknown?][] = id === 'kbase' ? (shell?.kbManage || shell?.kbCanned ? [['faqs', '#/kb', t('FAQs')], ['cats', '#/kb/categories', t('Categories'), shell.kbManage], ['canned', '#/kb/canned', t('Canned Responses'), shell.kbCanned]] : [])
      : id === 'dashboard' ? [['dash', '#/dashboard', t('Dashboard')], ['dir', '#/directory', t('Agent Directory')], ['profile', '#/profile', t('My Profile')]]
      : id === 'issues' ? [['issuelist', '#/issues', t('Issues')], ['services', '#/issues/services', t('Services')]]
      : id === 'users' ? [['users', '#/users', t('Users')], ['orgs', '#/orgs', t('Organizations')]] : []
    return rows.filter((r) => r.length < 4 || r[3]).map(([key, href, name]) => ({ key, href, name, on: section === id && sub === key }))
  }
  const toggle = () => { const next = !wide; localStorage.setItem('st-rail', next ? 'wide' : 'narrow'); setWide(next) }
  return (
    <nav className="rail" aria-label={t('Menu')} onScroll={() => setFly(null)}>
      <ul>
        {admin ? (
          <li className="switch"><a href="/scp/index.php" title={t('Switch to the Agent Panel')}><Icon d={NAV_ICONS.tickets!} size={20} /><span>{t('Agent Panel')}</span></a></li>
        ) : shell?.admin && (
          <li className="switch"><a href="/scp/admin.php" title={t('Switch to the Admin Panel')}><Icon d={NAV_ICONS.admin!} size={20} /><span>{t('Admin')}</span></a></li>
        )}
        {admin && ADMIN_TABS(!!shell?.audit).map((tab) => {
          const on = tab.key === 'dashboard' ? ['logs', 'system', 'audits'].includes(admin) : tab.key === 'emails' ? MAIL.includes(admin) : tab.key === 'settings' ? SET.includes(admin) : tab.key === 'manage' ? admin.startsWith('manage:') && !MAIL.includes(admin) && !SET.includes(admin) : tab.key === 'assets' ? admin === 'assets' : admin.startsWith('agent') || (tab.key === 'staff' && ['teams', 'roles', 'departments'].includes(admin))
          return item(tab.key, on, tab.name, tab.name, tab.href, NAV_ICONS[tab.icon] ?? NAV_ICONS.dot!,
            (tab.subs ?? []).map(([k, name, href]) => ({ key: k, name, href, on: admin === k })))
        })}
        {!admin && shell?.canCreate && (
          <li className="new"><a href="#/new" title={t('Open a New Ticket')}><Icon d={PLUS} size={18} /><span>{t('New Ticket')}</span></a></li>
        )}
        {!admin && shell?.nav.map((n) => item(n.id, n.id === section, n.name, n.title,
          n.id === 'tickets' ? '#/' : n.id === 'users' ? '#/users' : n.id === 'tasks' ? '#/tasks' : n.id === 'kbase' ? '#/kb' : n.id === 'dashboard' ? '#/dashboard' : n.id === 'issues' ? '#/issues' : '/scp/' + n.href,
          NAV_ICONS[n.id] ?? NAV_ICONS.dot!, subsOf(n.id)))}
        <li className="collapse">
          <button type="button" onClick={toggle}>
            <Icon d={wide ? 'M15 18l-6-6 6-6' : 'M9 18l6-6-6-6'} size={18} />
            <span>{wide ? t('Collapse menu') : t('Expand menu')}</span>
          </button>
        </li>
        {shell && (
          <li className={'nav-user' + (menu ? ' open' : '')}>
            <button type="button" className="nav-user-btn" aria-haspopup="true" aria-expanded={menu} title={shell.name} onClick={() => setMenu(!menu)}>
              <span className="nav-avatar" aria-hidden="true">{(shell.name[0] ?? '?').toUpperCase()}</span>
              <span>{shell.firstName}</span>
            </button>
            {menu && (
              <div className="nav-user-menu" role="menu">
                <div className="who">{shell.name}</div>
                <div className="theme" role="group" aria-label={t('Theme')}>
                  {([['light', t('Light'), SUN], ['dark', t('Dark'), MOON], ['system', t('System'), DESKTOP]] as const).map(([value, label, icon]) => (
                    <button key={value} type="button" className={getPref('st-theme', 'system') === value ? 'on' : ''} aria-pressed={getPref('st-theme', 'system') === value} onClick={() => onTheme(value)} title={label} aria-label={label}><Icon d={icon} /></button>
                  ))}
                </div>
                {shell.langs && shell.langs.length > 1 && (
                  <div className="langs" role="group" aria-label={t('Language')}>
                    {shell.langs.map((l) => (
                      <button key={l.code} type="button" className={l.code === shell.lang ? 'on' : ''} aria-pressed={l.code === shell.lang} onClick={() => onLang(l.code)}>{l.name}</button>
                    ))}
                  </div>
                )}
                <a role="menuitem" href="#/profile"><Icon d={USER} /> {t('Profile')}</a>
                <a role="menuitem" href="#/" onClick={(e) => { e.preventDefault(); void signOut() }}><Icon d={LOGOUT} /> {t('Log Out')}</a>
              </div>
            )}
          </li>
        )}
      </ul>
    </nav>
  )
}

function Header({ shell }: { shell: Shell | null }) {
  const dark = document.documentElement.dataset.theme === 'dark'
  const logo = dark && shell?.logoDark ? shell.logoDark : shell?.logo
  return (
    <header className="topbar">
      <a href="/scp/index.php" className={'logo' + (dark && !shell?.logoDark ? ' on-dark' : '')}>{logo && <img src={logo} alt="osTicket" />}</a>
    </header>
  )
}

function SubBar({ shell, search, section, admin }: { shell: Shell | null; search?: string; admin?: string; section: 'tickets' | 'users' | 'tasks' | 'kbase' | 'dashboard' | 'issues' }) {
  const [text, setText] = useState(search ?? '')
  useEffect(() => setText(search ?? ''), [search])
  return (
    <div className="subbar">
      <div className="crumbs"><span>{admin ? t('Admin panel') : t('Agent panel')}</span><i aria-hidden="true">›</i>{admin ? <a href={admin.startsWith('manage:') ? '#/admin/manage/' + admin.slice(7) : '#/admin/' + admin}>{SET.includes(admin) ? t('Settings') : MAIL.includes(admin) ? t('Emails') : admin.startsWith('manage:') ? t('Manage') : admin === 'assets' ? t('Assets') : admin === 'logs' || admin === 'system' || admin === 'audits' ? t('Dashboard') : admin === 'agents' ? t('Agents') : admin === 'teams' ? t('Teams') : admin === 'roles' ? t('Roles') : t('Departments')}</a> : section === 'users' ? <a href="#/users">{t('Users')}</a> : section === 'tasks' ? <a href="#/tasks">{t('Tasks')}</a> : section === 'kbase' ? <a href="#/kb">{t('Knowledgebase')}</a> : section === 'dashboard' ? <a href="#/dashboard">{t('Dashboard')}</a> : section === 'issues' ? <a href="#/issues">{t('Issues')}</a> : <a href="#/">{t('Tickets')}</a>}</div>
      {!admin && section === 'tickets' && <>
      <form className="search" role="search" onSubmit={(e) => { e.preventDefault(); location.hash = text.trim() ? link({ search: text.trim() }) : '#/' }}>
        <Icon d={SEARCH} />
        <input type="text" value={text} onChange={(e) => setText(e.target.value)} autoComplete="off" placeholder={t('Search tickets, users, or content...')} aria-label={t('Search')} />
        {search && <a className="clear" href="#/" aria-label={t('Clear search')} title={t('Clear search')}>×</a>}
      </form>
      {shell?.canCreate && (
        <a className="create" href="#/new"><Icon d={PLUS} size={18} /> {t('Create Ticket')}</a>
      )}
      </>}
    </div>
  )
}

function Views({ queues, counts, current, saved, onAdvanced, onDeleteSaved }: { queues: QueueNode[]; counts: Record<string, string>; current?: number; saved: SavedSearch[]; onAdvanced: () => void; onDeleteSaved: (id: number) => void }) {
  const item = (q: QueueNode, depth: number): React.ReactNode => (
    <li key={q.id}>
      <a className={`view depth-${depth}${q.id === current ? ' on' : ''}`} href={link({ queue: q.id })} aria-current={q.id === current ? 'page' : undefined}>
        <span className="name">{q.name}{q.hint && <small>{q.hint}</small>}</span>
        <span className="count">{counts['q' + q.id] ?? ''}</span>
      </a>
      {q.children.filter((c) => !c.private).map((c) => item(c, depth + 1))}
    </li>
  )
  const shared = queues.filter((q) => !q.private)
  const personal = queues.filter((q) => q.private)
  return (
    <aside className="views" aria-label={t('Views')}>
      <h2>{t('Views')}</h2>
      <ul>{shared.map((q) => item(q, 0))}</ul>
      {personal.length > 0 && (
        <>
          <h3>{t('Personal')}</h3>
          <ul>{personal.map((q) => item(q, 0))}</ul>
        </>
      )}
      {saved.length > 0 && (
        <>
          <h3>{t('Saved searches')}</h3>
          <ul>
            {saved.map((q) => (
              <li key={q.id} className="savedrow">
                <a className={'view' + (q.id === current ? ' on' : '')} href={link({ queue: q.id })} aria-current={q.id === current ? 'page' : undefined}><span className="name">{q.name}</span></a>
                <button type="button" className="link-btn" onClick={() => onDeleteSaved(q.id)} aria-label={`${t('Delete')}: ${q.name}`} title={t('Delete')}>✕</button>
              </li>
            ))}
          </ul>
        </>
      )}
      <button type="button" className="btn advbtn" onClick={onAdvanced}>⌕ {t('Advanced Search')}</button>
    </aside>
  )
}

function FiltersMenu({ sorts, onSort }: { sorts: TicketList['sorts']; onSort: (id: string) => void }) {
  const [open, setOpen] = useState(false)
  if (!sorts.length) return null
  return (
    <div className="menu">
      <button onClick={() => setOpen(!open)} aria-expanded={open}>▾ {t('Filters')}</button>
      {open && (
        <div className="pop">
          <div className="label">{t('Sort')}</div>
          {sorts.map((s) => (
            <button key={s.id} onClick={() => { setOpen(false); onSort(s.id) }}>{s.name}</button>
          ))}
        </div>
      )}
    </div>
  )
}

function Card({ row, cols, selected, queue, search, adv, checked, onCheck }: { row: Row; cols: TicketList['columns']; selected: boolean; queue?: number; search?: string; adv?: string; checked: boolean; onCheck: () => void }) {
  const idx = (k: string) => cols.findIndex((c) => c.kind === k || c.kind.includes(k))
  const skip = new Set([idx('number'), idx('lastupdate'), idx('subject')])
  const updated = row.cells[idx('lastupdate')] ?? ''
  const href = link({ queue, search, adv, ticket: row.id })
  return (
    <div className={'card' + (selected ? ' on' : '') + (checked ? ' checked' : '')}>
      <input type="checkbox" className="pick" checked={checked} onChange={onCheck} aria-label={t('Select ticket %s', row.number)} />
      <a className="cardlink" href={href} aria-current={selected ? 'true' : undefined}>
      <div className="top">
        <span className="src"><Icon d={ICONS[row.source] ?? ICONS.other!} /></span>
        <span className="num">{row.number}</span>
        <span className="when">{updated}</span>
      </div>
      <div className="subj">
        {row.overdue && <span className="od" title={t('Overdue')}><Icon d={CLOCK} /></span>}
        <span className="text">{row.subject}</span>
        {row.threads > 1 && <span className="meta"><Icon d={CHAT} size={14} /> {row.threads}</span>}
        {row.attachments > 0 && <span className="meta"><Icon d={CLIP} size={14} /> {row.attachments}</span>}
      </div>
      <div className="facts">
        {cols.map((c, i) => {
          const v = row.cells[i]
          if (skip.has(i) || !v) return null
          const pri = c.kind.includes('priority')
          return (
            <span key={c.id}>
              {c.heading}: {pri ? <b className={'pill ' + v.toLowerCase().replace(/[^a-z]+/g, '')}>{v}</b> : v}
            </span>
          )
        })}
      </div>
      </a>
    </div>
  )
}

/** The list view: one line per ticket, with the queue's own columns. */
function Table({ data, open, queue, search, adv, picked, onPick }: { data: TicketList; open?: number; queue?: number; search?: string; adv?: string; picked: number[]; onPick: (ids: number[]) => void }) {
  const all = data.rows.length > 0 && data.rows.every((r) => picked.includes(r.id))
  return (
    <div className="ttable">
      <table className="utable">
        <thead><tr>
          <th className="ck"><input type="checkbox" aria-label={t('Select all')} checked={all} onChange={() => onPick(all ? [] : data.rows.map((r) => r.id))} /></th>
          {data.columns.map((c) => <th key={c.id}>{c.heading}</th>)}
        </tr></thead>
        <tbody>
          {data.rows.map((r) => {
            const href = link({ queue, search, adv, ticket: r.id })
            return (
              <tr key={r.id} className={r.id === open || picked.includes(r.id) ? 'on' : ''}>
                <td className="ck"><input type="checkbox" checked={picked.includes(r.id)} onChange={() => onPick(picked.includes(r.id) ? picked.filter((x) => x !== r.id) : [...picked, r.id])} aria-label={t('Select ticket %s', r.number)} /></td>
                {data.columns.map((c, i) => {
                  const v = r.cells[i] ?? ''
                  if (c.kind.includes('number')) return <td key={c.id} className="nowrap"><a href={href}><strong>{r.number}</strong></a></td>
                  if (c.kind.includes('subject')) return (
                    <td key={c.id} className="subjcell">
                      {r.overdue && <span className="od" title={t('Overdue')}><Icon d={CLOCK} size={14} /></span>} <a href={href}>{r.subject}</a>
                      {r.threads > 1 && <span className="meta"> <Icon d={CHAT} size={14} /> {r.threads}</span>}
                      {r.attachments > 0 && <span className="meta"> <Icon d={CLIP} size={14} /> {r.attachments}</span>}
                    </td>
                  )
                  return <td key={c.id} className={c.kind.includes('lastupdate') ? 'nowrap' : undefined}>{v && c.kind.includes('priority') ? <b className={'pill ' + v.toLowerCase().replace(/[^a-z]+/g, '')}>{v}</b> : v}</td>
                })}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function BulkBar({ count, total, csrf, ids, rows, onAll, onClear, onDone }: { count: number; total: number; csrf: string; ids: number[]; rows: Row[]; onAll: () => void; onClear: () => void; onDone: () => void }) {
  const [opts, setOpts] = useState<Options | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  useEffect(() => { fetchOptions().then(setOpts).catch((e) => { if (e instanceof AuthError) location.href = '/scp/login.php' }) }, [])

  async function apply(field: 'status' | 'assignee', value: string) {
    setBusy(true)
    setMsg('')
    try {
      const r = await bulkChange(csrf, ids, field, value)
      setMsg(r.failed.length
        ? t('%1$s changed, %2$s failed: %3$s', r.done, r.failed.length, r.failed.map((f) => `#${f.number} ${f.message}`).join('; '))
        : t('Tickets changed: %s', r.done))
      if (r.done) onDone()
    } catch (e) {
      if (e instanceof AuthError) location.href = '/scp/login.php'
      else setMsg(e instanceof Error ? e.message : t('Something went wrong'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="bulk" role="toolbar" aria-label={t('Actions for the selected tickets')}>
      <strong>{tn('%s selected', '%s selected', count)}</strong>
      {count < total && <button type="button" className="link" onClick={onAll}>{t('Select all on this page')}</button>}
      <button type="button" className="link" onClick={onClear}>{t('Clear')}</button>
      {opts && (
        <>
          <select value="" disabled={busy || !count} aria-label={t('Status')} onChange={(e) => e.target.value && apply('status', e.target.value)}>
            <option value="">{t('Change status…')}</option>
            {opts.statuses.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
          {(opts.agents.length > 0 || opts.teams.length > 0) && (
            <select value="" disabled={busy || !count} aria-label={t('Assigned to')} onChange={(e) => e.target.value !== '' && apply('assignee', e.target.value === '-' ? '' : e.target.value)}>
              <option value="">{t('Assign to…')}</option>
              <option value="-">{t('Unassigned')}</option>
              {opts.agents.length > 0 && <optgroup label={t('Agents')}>{opts.agents.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
              {opts.teams.length > 0 && <optgroup label={t('Teams')}>{opts.teams.map((a) => <option key={a.key} value={a.key}>{a.name}</option>)}</optgroup>}
            </select>
          )}
        </>
      )}
      <BulkMore rows={rows} disabled={busy || !count} onDone={onDone} onGone={onClear} say={setMsg} />
      {msg && <span className="bulkmsg" role="status">{msg}</span>}
    </div>
  )
}

export default function App() {
  const route = useRoute()
  const [shell, setShell] = useState<Shell | null>(null)
  const [queues, setQueues] = useState<QueueNode[]>([])
  const [counts, setCounts] = useState<Record<string, string>>({})
  const [page, setPage] = useState(1)
  const [sort, setSort] = useState<string | undefined>()
  const [data, setData] = useState<TicketList | null>(null)
  const [error, setError] = useState('')
  const [, setThemeTick] = useState(0)
  const [picked, setPicked] = useState<number[]>([])
  const [reload, setReload] = useState(0)
  const [saved, setSaved] = useState<SavedSearch[]>([])
  const [dlg, setDlg] = useState<'adv' | 'save' | null>(null)
  const [compact, setCompact] = useState(() => localStorage.getItem('st-density') === 'compact')
  const [table, setTable] = useState(() => localStorage.getItem('st-layout') === 'list')
  const layout = (list: boolean) => { localStorage.setItem('st-layout', list ? 'list' : 'cards'); setTable(list) }
  const [saveName, setSaveName] = useState('')
  const [saveError, setSaveError] = useState('')
  const advObj: Adv = (() => { try { return route.adv ? (JSON.parse(route.adv) as Adv) : {} } catch { return {} } })()
  const toggleDensity = () => { const next = !compact; localStorage.setItem('st-density', next ? 'compact' : 'comfortable'); setCompact(next) }

  const fail = (e: unknown) => {
    if (e instanceof AuthError) location.href = '/scp/login.php'
    else setError(e instanceof Error ? e.message : t('Something went wrong'))
  }

  useEffect(() => {
    fetchShell().then((sh) => { setShell(sh); if (sh.force && !location.hash.startsWith('#/profile')) location.hash = '#/profile' }).catch(fail)
    fetchQueueData().then((d) => { setQueues(d.queues); setSaved(d.saved) }).catch(fail)
    fetchCounts().then(setCounts).catch(() => {})
  }, [])

  const wanted = route.queue
  useEffect(() => {
    let live = true
    setError('')
    fetchTickets({ queue: wanted, page, sort, q: route.search, adv: route.adv })
      .then((d) => { if (live) setData(d) })
      .catch(fail)
    return () => { live = false }
  }, [wanted, page, sort, route.search, route.adv, reload])

  // a change made on the ticket page (status, assignee, transfer, delete) refreshes the list at once
  useEffect(() => {
    const again = () => { setReload((n) => n + 1); fetchCounts(true).then(setCounts).catch(() => {}) }
    window.addEventListener('st-changed', again)
    return () => window.removeEventListener('st-changed', again)
  }, [])

  // live refresh: the list and the counts follow changes made by others, every 30 seconds
  useEffect(() => {
    const timer = setInterval(() => {
      if (document.hidden) return
      setReload((n) => n + 1)
      fetchCounts(true).then(setCounts).catch(() => {})
    }, 30000)
    return () => clearInterval(timer)
  }, [])

  // a new list (other view, search or page) starts with nothing selected
  useEffect(() => setPicked([]), [wanted, page, sort, route.search, route.adv])
  // another view starts at its first page, with the skeleton instead of the previous list. Opening a ticket from the
  // default view only puts that view's number in the address, which is not another view.
  const view = useRef({ wanted, search: route.search, adv: route.adv })
  useEffect(() => {
    const was = view.current
    view.current = { wanted, search: route.search, adv: route.adv }
    const same = was.search === route.search && was.adv === route.adv && (was.wanted === wanted || (was.wanted === undefined && wanted === data?.queue.id))
    if (same) return
    setData(null)
    setPage(1)
    setSort(undefined)
  }, [wanted, route.search, route.adv]) // eslint-disable-line react-hooks/exhaustive-deps

  // the list that is showing may have been answered with the default queue
  const queue = route.search || route.adv ? undefined : wanted ?? data?.queue.id
  const pages = data ? Math.max(1, Math.ceil(data.total / data.pageSize)) : 1
  const open = route.ticket

  return (
    <div className={'shell' + (open ? ' reading' : '')}>
      <Rail admin={route.admin ? (route.admin.kind === 'manage' ? 'manage:' + route.admin.res : route.admin.kind) : undefined} sub={route.issues ? (route.issues.view === 'services' ? 'services' : 'issuelist') : route.dash ? 'dash' : route.dir ? 'dir' : route.profile ? 'profile' : route.kb ? (route.kb.view === 'cats' ? 'cats' : route.kb.view === 'canned' ? 'canned' : 'faqs') : route.orgs ? 'orgs' : 'users'} section={route.issues ? 'issues' : route.dash || route.dir || route.profile ? 'dashboard' : route.kb ? 'kbase' : route.tasks ? 'tasks' : route.users || route.orgs ? 'users' : 'tickets'} shell={shell} onTheme={(v) => { applyTheme(v); setThemeTick((n) => n + 1) }} />
      <div className="content">
      <Header shell={shell} />
      <SubBar admin={route.admin ? (route.admin.kind === 'manage' ? 'manage:' + route.admin.res : route.admin.kind) : undefined} shell={shell} search={route.search} section={route.issues ? 'issues' : route.dash || route.dir || route.profile ? 'dashboard' : route.kb ? 'kbase' : route.tasks ? 'tasks' : route.users || route.orgs ? 'users' : 'tickets'} />
      {route.full ? <div className="body usersbody"><div className="dirmain"><TicketPage id={route.full} key={route.full} /></div></div> : route.admin ? <div className="body usersbody"><div className="dirmain">{adminScreen(route.admin)}</div></div> : route.issues ? <div className="body usersbody"><div className="dirmain">{
        route.issues.view === 'new' ? <IssueForm key="new" /> : route.issues.view === 'edit' && route.issues.id ? <IssueForm id={route.issues.id} key={'e' + route.issues.id} /> :
        route.issues.view === 'one' && route.issues.id ? <IssuePage id={route.issues.id} key={route.issues.id} /> : route.issues.view === 'services' ? <Services /> : <IssueListPage />}</div></div> : route.dash ? <div className="body usersbody"><div className="dirmain"><Dashboard /></div></div> : route.dir ? <div className="body usersbody"><div className="dirmain"><Directory /></div></div> : route.profile ? <div className="body usersbody"><div className="dirmain"><MyProfile onTheme={(v) => { applyTheme(v); setThemeTick((n) => n + 1) }} /></div></div> : route.kb ? <div className="body usersbody"><div className="dirmain">{
        route.kb.view === 'faq' && route.kb.id ? <FaqView id={route.kb.id} key={route.kb.id} /> :
        route.kb.view === 'faqedit' && route.kb.id ? <FaqEdit id={route.kb.id} key={'e' + route.kb.id} /> :
        route.kb.view === 'faqnew' ? <FaqEdit cid={route.kb.id} key={'n' + (route.kb.id ?? 0)} /> :
        route.kb.view === 'cats' ? <Categories edit={route.kb.id} /> :
        route.kb.view === 'canned' ? <CannedList edit={route.kb.id} /> :
        <KbBrowse cid={route.kb.id} key={route.kb.id ?? 0} />}</div></div> : route.tasks ? <div className="body usersbody"><div className="dirmain"><TaskList queue={route.tq ?? 'open'} task={route.task} /></div></div> : route.orgs || route.users ? <div className="body usersbody"><div className="dirmain">{route.orgs ? (route.org ? <OrgPage id={route.org} /> : <OrgList />) : route.user ? <UserPage id={route.user} /> : <Users />}</div></div> :
      <div className={'body' + (route.create ? ' creating' : table ? ' listview' : '')}>
        <Views queues={queues} counts={counts} current={route.search || route.adv || route.create ? undefined : queue} saved={saved} onAdvanced={() => setDlg('adv')}
          onDeleteSaved={async (id) => { if (!shell) return; try { await deleteSearch(shell.csrf, id); setSaved((l) => l.filter((x) => x.id !== id)); if (wanted === id) location.hash = '#/' } catch (e) { fail(e) } }} />
        {route.create ? <NewTicket key={`${route.from ?? 0}-${route.forUser ?? 0}`} from={route.from} forUser={route.forUser} /> : <>
        <section className="list" aria-label={t('Tickets')}>
          <div className="head">
            <h1>{data?.queue.name ?? '…'}{data && <span className="count">({data.total})</span>}</h1>
            <span className="spacer" />
            {route.adv && shell && <button type="button" className="btn" onClick={() => { setSaveName(''); setSaveError(''); setDlg('save') }}>{t('Save search')}</button>}
            {route.adv && <button type="button" className="btn" onClick={() => setDlg('adv')}>{t('Edit search')}</button>}
            <span className="viewswitch" role="group" aria-label={t('View')}>
              <button type="button" className="btn" aria-pressed={!table} onClick={() => layout(false)}>{t('Cards')}</button>
              <button type="button" className="btn" aria-pressed={table} onClick={() => layout(true)}>{t('List')}</button>
            </span>
            <button type="button" className="btn dens" onClick={toggleDensity} aria-pressed={compact} title={t('Density')}>{compact ? t('Comfortable') : t('Compact')}</button>
            {data && data.total > 0 && <a className="btn" href={ticketsExportUrl(queue, route.search, route.adv)}>{t('Export')}</a>}
            {data && <FiltersMenu sorts={data.sorts} onSort={(s) => { setData(null); setPage(1); setSort(s) }} />}
          </div>
          {shell && picked.length > 0 && data && (
            <BulkBar count={picked.length} total={data.rows.length} csrf={shell.csrf} ids={picked} rows={data.rows.filter((r) => picked.includes(r.id))}
              onAll={() => setPicked(data.rows.map((r) => r.id))} onClear={() => setPicked([])}
              onDone={() => { setReload((n) => n + 1); fetchCounts(true).then(setCounts).catch(() => {}) }} />
          )}
          {error && <div className="state err">{error}</div>}
          {!data && !error && <SkCards />}
          {data && !data.rows.length && <div className="state">{t('Query returned 0 results.')}</div>}
          {table && data && data.rows.length > 0 && <div className={compact ? 'compact' : undefined}><Table data={data} open={open} queue={queue} search={route.search} adv={route.adv} picked={picked} onPick={setPicked} /></div>}
          {!table && <div className={'cards' + (compact ? ' compact' : '')}>
            {data?.rows.map((r) => (
              <Card key={r.id} row={r} cols={data.columns} selected={r.id === open} queue={queue} search={route.search} adv={route.adv}
                checked={picked.includes(r.id)} onCheck={() => setPicked(picked.includes(r.id) ? picked.filter((x) => x !== r.id) : [...picked, r.id])} />
            ))}
          </div>}
          {data && (
            <div className="foot">
              <span>{data.total ? t('%1$s–%2$s of %3$s', (data.page - 1) * data.pageSize + 1, Math.min(data.total, data.page * data.pageSize), data.total) : ''}</span>
              <span className="pager">
                <button disabled={page <= 1} onClick={() => { setData(null); setPage(page - 1) }}>{t('Previous')}</button>
                <button disabled={page >= pages} onClick={() => { setData(null); setPage(page + 1) }}>{t('Next')}</button>
              </span>
            </div>
          )}
        </section>
        <section className="pane" aria-label={t('Ticket')}>
          {open ? (
            <>
              <div className="panebar">
                <a className="back" href={link({ queue })}>← {t('Back to the list')}</a>
                <a className="expand" href={`#/full/${open}`} title={t('Open full page')}><Icon d={EXPAND} /> {t('Open full page')}</a>
              </div>
              <TicketPage id={open} key={open} embedded />
            </>
          ) : (
            <div className="empty">{t('Select a ticket to read it here')}</div>
          )}
        </section>
        </>}
      </div>}
      </div>
      {dlg === 'adv' && <AdvSearch initial={advObj} onClose={() => setDlg(null)} onSearch={(a) => { setDlg(null); setPage(1); location.hash = link({ adv: JSON.stringify(a) }) }} />}
      {dlg === 'save' && shell && (
        <Dialog title={t('Save search')} onClose={() => setDlg(null)}>
          <label className="dfield"><span>{t('Name')}</span><input type="text" autoFocus value={saveName} onChange={(e) => setSaveName(e.target.value)} /></label>
          {saveError && <p className="error" role="alert">{saveError}</p>}
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDlg(null)}>{t('Cancel')}</button>
            <button type="button" className="send" disabled={!saveName.trim()} onClick={async () => {
              try {
                const r = await saveSearch(shell.csrf, saveName.trim(), advObj)
                const d = await fetchQueueData(); setQueues(d.queues); setSaved(d.saved)
                setDlg(null); location.hash = `#/queue/${r.id}`
              } catch (e) { if (e instanceof AuthError) location.href = '/scp/login.php'; else setSaveError(e instanceof Error ? e.message : t('Something went wrong')) }
            }}>{t('Save search')}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
