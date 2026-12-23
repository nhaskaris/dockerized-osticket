import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { t } from './i18n'
import { ApiError, get, go, here, url } from './capi'
import { Link, Raw, Spinner } from './PortalUi'

type Named = { id: number; name: string }
type Filters = { topics: Named[]; categories: Named[] }

function useLoad<T>(route: string, params: Record<string, string | number>) {
  const [d, setD] = useState<T | null>(null)
  const [err, setErr] = useState('')
  const key = JSON.stringify(params)
  useEffect(() => {
    setD(null); setErr('')
    get<T>(route, params).then(setD).catch((e) => setErr(e instanceof ApiError ? e.message : t('Something went wrong')))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route, key])
  return { d, err }
}

function SearchBox() {
  const [q, setQ] = useState('')
  const submit = (e: FormEvent) => { e.preventDefault(); go(url(`kb/faq.php?a=search&q=${encodeURIComponent(q)}`)) }
  return (
    <div className="searchbar">
      <form onSubmit={submit}>
        <input type="text" name="q" className="search" placeholder={t('Search our knowledge base')} value={q} onChange={(e) => setQ(e.target.value)} />
      </form>
    </div>
  )
}

const Cols = ({ side, children }: { side: ReactNode; children: ReactNode }) => (
  <div className="row"><div className="span8">{children}</div><div className="span4"><div className="sidebar">{side}</div></div></div>
)

const Failed = ({ err }: { err: string }) => <div className="msg-page"><p>{err}</p><Link to="kb/index.php">{t('Back To Index')}</Link></div>

// ---- the categories
type Cat = { id: number; name: string; count: number; description: string; subs: { id: number; name: string; count: number }[]; faqs: { id: number; question: string }[] }
export function KbHome() {
  const { d, err } = useLoad<{ categories: Cat[]; topics: Named[] }>('kb', {})
  if (err) return <Failed err={err} />
  if (!d) return <Spinner />
  return (
    <Cols side={<>
      <div className="searchbar">
        <select name="topicId" style={{ width: '100%', maxWidth: '100%' }} value="" onChange={(e) => e.target.value && go(url(`kb/faq.php?a=search&topicId=${e.target.value}`))}>
          <option value="">—{t('Browse by Topic')}—</option>
          {d.topics.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
      </div>
      <br />
      <SearchBox />
    </>}>
      {d.categories.length === 0 ? t('NO FAQs found') : (
        <>
          <div>{t('Click on the category to browse FAQs.')}</div>
          <ul id="kb">
            {d.categories.map((c) => (
              <li key={c.id}><i />
                <div style={{ marginInlineStart: 45 }}>
                  <h4><Link to={`kb/faq.php?cid=${c.id}`}>{c.name}{c.count ? ` (${c.count})` : ''}</Link></h4>
                  <Raw className="faded" html={c.description} />
                  {c.subs.length > 0 && <div style={{ paddingBottom: 15 }}>{c.subs.map((s) => <div key={s.id}><i className="icon-folder-open" /> <Link to={`kb/faq.php?cid=${s.id}`}>{`${s.name} (${s.count})`}</Link></div>)}</div>}
                  {c.faqs.map((f) => <div key={f.id} className="popular-faq"><i className="icon-file-alt" /> <Link to={`kb/faq.php?id=${f.id}`}>{f.question}</Link></div>)}
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </Cols>
  )
}

// ---- search results
export function KbSearch() {
  const q = here().q
  const params = { q: q.get('q') ?? '', cid: q.get('cid') ?? '', topicId: q.get('topicId') ?? '' }
  const { d, err } = useLoad<{ faqs: { id: number; question: string }[] } & Filters>('kbsearch', params)
  if (err) return <Failed err={err} />
  if (!d) return <Spinner />
  return (
    <Cols side={<>
      <SearchBox />
      <div className="content">
        <section><div className="header">{t('Help Topics')}</div>{d.topics.map((x) => <div key={x.id}><Link to={`kb/faq.php?a=search&topicId=${x.id}`}>{x.name}</Link></div>)}</section>
        <section><div className="header">{t('Categories')}</div>{d.categories.map((x) => <div key={x.id}><Link to={`kb/faq.php?a=search&cid=${x.id}`}>{x.name}</Link></div>)}</section>
      </div>
    </>}>
      <h1>{t('Frequently Asked Questions')}</h1>
      <div><strong>{t('Search Results')}</strong></div>
      {d.faqs.length === 0
        ? <strong className="faded">{t('The search did not match any FAQs.')}</strong>
        : <div id="faq">{t('%d FAQs matched your search criteria.', d.faqs.length)}<ol>{d.faqs.map((f) => <li key={f.id}><Link to={`kb/faq.php?id=${f.id}`}>{f.question}</Link></li>)}</ol></div>}
    </Cols>
  )
}

// ---- one category
export function KbCategory({ id }: { id: number }) {
  const { d, err } = useLoad<{ name: string; description: string; subs: { id: number; name: string; count: number }[]; faqs: { id: number; question: string; files: boolean }[]; hasChildren: boolean; topics: Named[] }>('kbcat', { cid: id })
  if (err) return <Failed err={err} />
  if (!d) return <Spinner />
  return (
    <Cols side={<>
      <SearchBox />
      <div className="content"><section><div className="header">{t('Help Topics')}</div>{d.topics.map((x) => <Link key={x.id} to={`kb/faq.php?a=search&topicId=${x.id}`}>{x.name}</Link>)}</section></div>
    </>}>
      <h1>{d.name}</h1>
      <Raw html={d.description} />
      {d.subs.length > 0 && <div>{d.subs.map((s) => <div key={s.id}><i className="icon-folder-open-alt" /> <Link to={`kb/faq.php?cid=${s.id}`}>{`${s.name} (${s.count})`}</Link></div>)}</div>}
      <hr />
      {d.faqs.length > 0
        ? <><h2>{t('Frequently Asked Questions')}</h2><div id="faq"><ol>{d.faqs.map((f) => <li key={f.id}><Link to={`kb/faq.php?id=${f.id}`}>{f.question}{f.files ? <>&nbsp;<span className="Icon file" /></> : null}</Link></li>)}</ol></div></>
        : !d.hasChildren && <strong>{t('This category does not have any FAQs.')} <Link to="kb/index.php">{t('Back To Index')}</Link></strong>}
    </Cols>
  )
}

// ---- one article
export function Faq({ id }: { id: number }) {
  const { d, err } = useLoad<{ question: string; html: string; updated: string; category: { id: number; name: string } | null; files: { name: string; url: string }[]; topics: string[] } & Filters>('faq', { id })
  if (err) return <Failed err={err} />
  if (!d) return <Spinner />
  return (
    <Cols side={<>
      <SearchBox />
      <div className="content">
        {d.files.length > 0 && <section><strong>{t('Attachments')}:</strong>{d.files.map((f) => <div key={f.url}><a href={f.url} className="no-pjax"><i className="icon-file" /> {f.name}</a></div>)}</section>}
        {d.topics.length > 0 && <section><strong>{t('Help Topics')}</strong>{d.topics.map((n) => <div key={n}>{n}</div>)}</section>}
      </div>
    </>}>
      <h1>{t('Frequently Asked Question')}</h1>
      <div id="breadcrumbs" style={{ paddingTop: 2 }}>
        <Link to="kb/index.php">{t('All Categories')}</Link>
        {d.category && <> &raquo; <Link to={`kb/faq.php?cid=${d.category.id}`}>{d.category.name}</Link></>}
      </div>
      <div className="faq-content">
        <div className="article-title flush-left">{d.question}</div>
        <div className="faded">{t('Last Updated %s', d.updated)}</div>
        <br />
        <Raw className="thread-body bleed" html={d.html} />
      </div>
    </Cols>
  )
}
