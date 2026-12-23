import { useEffect, useState } from 'react'
import { t } from './i18n'
import { ApiError, get, go, here, OST, setCsrf, url, type Session } from './capi'
import { Link, Raw, SessionCtx, Spinner, Toasts, useLoc } from './PortalUi'
import { Login, Lookup, PwReset, Register, Profile, EmailChange } from './PortalAuth'
import { Faq, KbCategory, KbHome, KbSearch } from './PortalKb'
import { OpenTicket } from './PortalOpen'
import { Status } from './PortalStatus'
import { TicketEdit, TicketList, TicketView } from './PortalTickets'

// ---- the page frame: logo, menu, footer
function Frame({ s, active, children }: { s: Session; active: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  const u = s.user
  const home = (to: string) => url(to)
  const label = (key: string) => t(key)
  const qs = new URLSearchParams(location.search)
  const langLink = (code: string) => { qs.set('lang', code); return `?${qs.toString()}` }
  return (
    <div id="container">
      <div id="header">
        <a className="pull-left" id="logo" href={home('index.php')} title={t('Support Center')} onClick={(e) => { e.preventDefault(); go(home('index.php')) }}>
          <span className="valign-helper" />
          <img src={`${s.logo}?lang=${encodeURIComponent(s.lang || 'en_US')}`} alt={s.title} />
        </a>
        <button id="nav-toggle" aria-expanded={open} aria-controls="main-nav" onClick={() => setOpen(!open)}>☰</button>
        <nav id="main-nav" role="navigation" className={open ? 'open' : ''} onClick={() => setOpen(false)}>
          <ul className="flush-left" />
          <ul className="flush-right">
            <li><Link to="index.php" className={`home${active === 'home' ? ' active' : ''}`}>{label('Home')}</Link></li>
            {s.nav.kb && <li><Link to="kb/index.php" className={`kb${active === 'kb' ? ' active' : ''}`}>{label('KB')}</Link></li>}
            {s.nav.status && <li><Link to="status.php" className={`system-status${active === 'system-status' ? ' active' : ''}`}>{t('System Status')}</Link></li>}
            {s.nav.open && <li><Link to="open.php" className={`new${active === 'new' ? ' active' : ''}`}>{label('New ticket')}</Link></li>}
            {u && !u.guest && <li><Link to="tickets.php" className={`tickets${active === 'tickets' ? ' active' : ''}`}>{`${label('Tickets')} (${u.tickets})`}</Link></li>}
            {u && u.guest && <li><Link to={`tickets.php?id=${u.ticketId}`} className={`tickets${active === 'tickets' ? ' active' : ''}`} title={t('View ticket status')}>{t('View Ticket Thread')}</Link></li>}
            {!u && <li><Link to="view.php" className={`status${active === 'status' ? ' active' : ''}`}>{t('Check Ticket Status')}</Link></li>}
            {u && !u.guest && <li><Link to="profile.php">{t('Profile')}</Link></li>}
            {u && !u.guest && (
              <li className="guest-cta"><span className="guest-label">{u.name}</span><a className="signin-link" href={u.logout}>{t('Sign Out')}</a></li>
            )}
            {!u && s.registration === 'public' && (
              <li className="guest-cta"><span className="guest-label">{t('Guest User')}</span><Link to="login.php" className="signin-link">{t('Sign In')}</Link></li>
            )}
            {!u && s.registration !== 'public' && s.registration !== 'disabled' && <li><Link to="login.php">{t('Sign In')}</Link></li>}
            {u && u.guest && <li><a href={u.logout}>{t('Sign Out')}</a></li>}
            {s.langs.map((l) => {
              const [lang, loc] = l.code.split('_')
              return <li key={l.code} className="lang"><a className={`flag flag-${(loc || lang).toLowerCase()}`} href={langLink(l.code)} title={l.name}>&nbsp;</a></li>
            })}
          </ul>
        </nav>
      </div>
      <div id="content">{children}</div>
      <div id="footer" style={{ width: '100%', boxSizing: 'border-box' }}>
        <div className="footer-content">
          <div className="footer-left"><p>{t('Copyright ©')} {new Date().getFullYear()} {s.company} - {t('All rights reserved.')}</p></div>
          <div className="footer-right"><a id="poweredBy" href={s.poweredBy} target="_blank" rel="noreferrer">{t('Helpdesk software - powered by osTicket')}</a></div>
        </div>
      </div>
    </div>
  )
}

// ---- home page and the other pages of the site
type Home = {
  image: string; html: string; featured: { name: string; articles: { id: number; question: string; teaser: string }[] }[]
  sidebar: Sidebar
}
type Sidebar = { faqs: { id: number; question: string }[]; pages: { slug: string; name: string }[] }

function Side({ side }: { side: Sidebar }) {
  if (!side.faqs.length && !side.pages.length) return null
  return (
    <div className="sidebar pull-right" style={{ width: '100%', marginTop: 20 }}>
      <div className="content" style={{ display: 'flex', justifyContent: 'space-around', flexWrap: 'wrap' }}>
        {side.faqs.length > 0 && (
          <section style={{ flex: 1, minWidth: 250, margin: 10 }}>
            <div className="header">{t('Featured Questions')}</div>
            {side.faqs.map((f) => <div key={f.id}><Link to={`kb/faq.php?id=${f.id}`}>{f.question}</Link></div>)}
          </section>
        )}
        {side.pages.length > 0 && (
          <section style={{ flex: 1, minWidth: 250, margin: 10 }}>
            <div className="header">{t('Other Resources')}</div>
            {side.pages.map((p) => <div key={p.slug}><Link to={`pages/${p.slug}`}>{p.name}</Link></div>)}
          </section>
        )}
      </div>
    </div>
  )
}

function HomePage() {
  const [d, setD] = useState<Home | null>(null)
  useEffect(() => { get<Home>('home').then(setD).catch(() => undefined) }, [])
  if (!d) return <Spinner />
  return (
    <div id="landing_page" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', textAlign: 'center', width: '100%' }}>
      {d.image && <div className="hp-banner" style={{ width: '100%', overflow: 'hidden', marginBottom: 20 }}><img src={d.image} alt="" style={{ maxWidth: '100%', height: 'auto', display: 'block', margin: '0 auto' }} /></div>}
      <div className="main-content" style={{ width: '90%', maxWidth: 960, margin: '0 auto' }}>
        <Raw className="thread-body" html={d.html || `<h1>${t('Welcome to the Support Center')}</h1>`} />
        <Side side={d.sidebar} />
        {d.featured.length > 0 && (
          <div className="kb-section" style={{ marginTop: 40, textAlign: 'start' }}>
            <h1 style={{ textAlign: 'center', borderBottom: '1px solid #ddd', paddingBottom: 10 }}>{t('Featured Knowledge Base Articles')}</h1>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 20, justifyContent: 'center', marginTop: 20 }}>
              {d.featured.map((c) => (
                <div key={c.name} className="featured-category front-page" style={{ flex: 1, minWidth: 300, maxWidth: 450 }}>
                  <i className="icon-folder-open icon-2x" />
                  <div className="category-name" style={{ fontWeight: 'bold', fontSize: '1.2em', marginBottom: 10 }}>{c.name}</div>
                  {c.articles.map((a) => (
                    <div key={a.id} className="article-headline" style={{ marginBottom: 15 }}>
                      <div className="article-title"><Link to={`kb/faq.php?id=${a.id}`}>{a.question}</Link></div>
                      <div className="article-teaser" style={{ color: '#666', fontSize: '.9em' }}>{a.teaser}</div>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

function SitePage({ slug }: { slug: string }) {
  const [d, setD] = useState<{ name: string; html: string; sidebar: Sidebar } | null>(null)
  const [missing, setMissing] = useState(false)
  useEffect(() => { get<{ name: string; html: string; sidebar: Sidebar }>('page', { slug }).then(setD).catch(() => setMissing(true)) }, [slug])
  if (missing) return <div className="msg-page"><h1>{t('Page Not Found')}</h1></div>
  if (!d) return <Spinner />
  return (
    <div style={{ width: '90%', maxWidth: 960, margin: '0 auto' }}>
      <h1>{d.name}</h1>
      <Raw className="thread-body" html={d.html} />
      <Side side={d.sidebar} />
    </div>
  )
}

// ---- which screen belongs to the address
// the classic stylesheet of one group of screens; only one is on at a time, as on the classic pages
const SHEETS: Record<string, string> = { 'login.php': 'auth', 'account.php': 'auth', 'profile.php': 'auth', 'pwreset.php': 'auth', 'status.php': 'status', 'view.php': 'access' }
function useSheet(page: string) {
  const want = SHEETS[page] ?? ''
  const [ready, setReady] = useState('')
  useEffect(() => {
    document.querySelectorAll<HTMLLinkElement>('link[data-sheet]').forEach((l) => { if (l.dataset.sheet !== want) l.remove() })
    if (!want || document.querySelector(`link[data-sheet="${want}"]`)) { setReady(want); return }
    const l = document.createElement('link')
    l.rel = 'stylesheet'; l.href = `${OST.root}css/modern/${want}.css`; l.dataset.sheet = want
    l.onload = l.onerror = () => setReady(want)
    document.head.appendChild(l)
  }, [want])
  return ready === want
}

function Screen({ s }: { s: Session }) {
  const { path, q } = here()
  const loaded = useSheet(path.replace(/\/+$/, ''))
  if (!loaded) return <Spinner />
  if (s.user?.mustChangePassword && path !== 'profile.php' && path !== 'logout.php')
    return <Profile forced />
  const page = path.replace(/\/+$/, '')
  if (page === '' || page === 'index.php') return <HomePage />
  switch (page) {
    case 'open.php': return <OpenTicket />
    case 'tickets.php':
      if (!s.user) { location.href = url('login.php'); return <Spinner /> }
      if (q.get('a') === 'edit' && q.get('id')) return <TicketEdit id={Number(q.get('id'))} />
      if (q.get('id') || s.user.guest) return <TicketView id={Number(q.get('id') || s.user.ticketId)} />
      return <TicketList />
    case 'view.php': return <Lookup />
    case 'login.php': return s.user && !s.user.guest ? <TicketsRedirect /> : <Login />
    case 'account.php': return <Register />
    case 'profile.php': return <Profile />
    case 'email-change.php': return <EmailChange />
    case 'pwreset.php': return <PwReset />
    case 'status.php': return <Status />
    case 'kb/index.php': case 'kb': return <KbHome />
    case 'kb/faq.php':
      if (q.get('id')) return <Faq id={Number(q.get('id'))} />
      if (q.get('a') === 'search' || q.get('q') || q.get('topicId')) return <KbSearch />
      if (q.get('cid')) return <KbCategory id={Number(q.get('cid'))} />
      return <KbHome />
    default:
      if (page.startsWith('pages/') && OST.slug) return <SitePage slug={OST.slug} />
      return <div className="msg-page"><h1>{t('Page Not Found')}</h1></div>
  }
}

function TicketsRedirect() {
  useEffect(() => go(url('tickets.php'), true), [])
  return <Spinner />
}

const activeNav = (path: string) =>
  path === '' || path === 'index.php' ? 'home' : path.startsWith('kb') ? 'kb' : path === 'open.php' ? 'new' : path === 'tickets.php' ? 'tickets'
    : path === 'status.php' ? 'system-status' : path === 'view.php' || path === 'login.php' ? 'status' : ''

function Shell() {
  useLoc()
  const [s, setS] = useState<Session | null>(null)
  const [failed, setFailed] = useState('')
  useEffect(() => {
    get<Session>('session').then((x) => {
      setCsrf(x.csrf)
      document.documentElement.style.setProperty('--header-bg', x.headerColor)
      document.documentElement.style.setProperty('--footer-bg', x.footerColor)
      if (x.lang) document.documentElement.lang = x.lang.replace('_', '-')
      if (x.rtl) { document.documentElement.dir = 'rtl'; document.documentElement.classList.add('rtl') }
      setS(x)
    }).catch((e) => setFailed(e instanceof ApiError ? e.message : t('Something went wrong')))
  }, [])
  if (failed) return <div className="msg-page"><h1>{failed}</h1></div>
  if (!s) return <Spinner />
  const { path } = here()
  if (s.offline)
    return <div className="msg-page offline"><h1>{s.title}</h1><p>{t('Support Ticket System is offline')}</p></div>
  return (
    <SessionCtx.Provider value={s}>
      <Frame s={s} active={activeNav(path.replace(/\/+$/, ''))}><Screen s={s} /></Frame>
    </SessionCtx.Provider>
  )
}

export default function Portal() {
  return <Toasts><Shell /></Toasts>
}

