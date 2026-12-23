import { useEffect, useRef, useState } from 'react'
import {
  AuthError, catAct, cannedAct, faqAct, faqPrintUrl, fetchCannedList, fetchCannedForm, fetchCat, fetchCats, fetchFaq, fetchFaqForm, fetchKb, saveCanned, saveCat, saveFaq,
  type CannedForm, type CannedRow, type CatForm, type CatRow, type FaqForm, type FaqPage, type FileKeep, type KbCategory, type Langs, type KbData,
} from './api'
import { Dialog } from './Actions'
import RichEditor from './RichEditor'
import { t, fileSize } from './i18n'
import { SkPage, SkRows } from './Skeleton'

const msg = (e: unknown) => (e instanceof Error ? e.message : t('Something went wrong'))
const bye = () => { location.href = '/scp/login.php' }
const fail = (e: unknown, set: (m: string) => void) => { if (e instanceof AuthError) bye(); else set(msg(e)) }
const size = fileSize

function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [n, setN] = useState(0)
  useEffect(() => {
    let live = true
    load().then((d) => { if (live) { setData(d); setError('') } }).catch((e) => { if (live) fail(e, setError) })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n])
  return { data, error, reload: () => setN((x) => x + 1), setData }
}

function Crumbs({ items }: { items: { href?: string; label: string }[] }) {
  return <nav className="kbcrumbs" aria-label={t('Breadcrumb')}>{items.map((c, i) => <span key={i}>{i > 0 && <i aria-hidden="true"> › </i>}{c.href ? <a href={c.href}>{c.label}</a> : c.label}</span>)}</nav>
}

/* ---- FAQs: all categories, one category or the search results ---- */
export function KbBrowse({ cid }: { cid?: number }) {
  const [q, setQ] = useState('')
  const [applied, setApplied] = useState('')
  const [topic, setTopic] = useState(0)
  const [cat, setCat] = useState(0)
  useEffect(() => { setCat(cid ?? 0) }, [cid])
  const searching = applied !== '' || topic > 0
  const { data, error } = useLoad(() => fetchKb(searching ? { q: applied, topic, cid: cat || undefined } : { cid }), [applied, topic, cat, cid, searching])

  const clear = () => { setQ(''); setApplied(''); setTopic(0); if (!cid) setCat(0) }
  const faqRows = (rows: NonNullable<KbData['faqs']>) => (
    <ul className="kbrows">
      {rows.map((f) => (
        <li key={f.id}>
          <a className="kbrow" href={`#/kb/faq/${f.id}`}>
            <span className="kbrow-main">
              <span className="kbrow-title">{f.question}{f.attachments && <span title={t('Attachments')}> 📎</span>}</span>
              {f.excerpt && <span className="kbrow-excerpt">{f.excerpt}</span>}
              {searching && f.category && <span className="kbrow-cat">{f.category.name}</span>}
            </span>
            <span className="kbrow-side"><span className={'badge ' + (f.published ? 'open' : 'closed')}>{f.visibility}</span><small className="muted">{f.updated}</small></span>
          </a>
        </li>
      ))}
    </ul>
  )
  const catCard = (c: KbCategory) => (
    <article key={c.id} className="kbcard">
      <header>
        <h3><a href={`#/kb/cat/${c.id}`}>{c.name}</a></h3>
        <span className="kbcount">{c.faqs}</span>
      </header>
      <div className="kbmeta"><span className={'kbvis' + (c.public ? ' pub' : '')}>{c.type}</span><small className="muted">{t('Last Updated')} {c.updated}</small></div>
      {c.description && <div className="kbdesc" dangerouslySetInnerHTML={{ __html: c.description }} />}
      {c.children && c.children.length > 0 && <div className="kbchips">{c.children.map((s) => <a key={s.id} href={`#/kb/cat/${s.id}`}>{s.name} <small>{s.faqs}</small></a>)}</div>}
      {c.top ? (c.top.length > 0 ? (
        <ul className="kbtop">{c.top.map((f) => <li key={f.id}><a href={`#/kb/faq/${f.id}`}>{f.question}</a></li>)}</ul>
      ) : (
        <p className="muted kbnone">{t('No articles yet')}{data?.can.manage && <> · <a href={`#/kb/faq/new/${c.id}`}>{t('Add an article')}</a></>}</p>
      )) : null}
      {c.faqs > 0 && <a className="kbmore" href={`#/kb/cat/${c.id}`}>{t('View all')} →</a>}
    </article>
  )
  const title = searching ? t('Search Results') : data?.mode === 'category' ? data.category?.fullName : t('Knowledgebase')

  return (
    <div className="users kb">
      <div className="kbhead">
        <h1>{title}{data?.faqs && <span className="count">({data.faqs.length})</span>}</h1>
        <div className="toolbar">
          {data?.can.manage && data.mode === 'home' && <a className="btn" href="#/kb/categories/new">＋ {t('Add Category')}</a>}
          {data?.can.manage && data.mode === 'category' && data.category && <a className="btn" href={`#/kb/categories/${data.category.id}`}>{t('Edit Category')}</a>}
          {data?.can.manage && <a className="btn primary" href={`#/kb/faq/new${cid ? '/' + cid : ''}`}>＋ {t('Add New FAQ')}</a>}
        </div>
      </div>
      <form className="kbsearch" role="search" onSubmit={(e) => { e.preventDefault(); setApplied(q.trim()) }}>
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off" placeholder={t('Search the knowledgebase')} aria-label={t('Search')} />
        <select aria-label={t('Category')} value={cat} onChange={(e) => setCat(Number(e.target.value))}>
          <option value={0}>{t('All Categories')}</option>
          {data?.filters.categories.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.count})</option>)}
        </select>
        {data && data.filters.topics.length > 0 && (
          <select aria-label={t('Help Topic')} value={topic} onChange={(e) => setTopic(Number(e.target.value))}>
            <option value={0}>{t('All Topics')}</option>
            {data.filters.topics.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.count})</option>)}
          </select>
        )}
        <button type="submit" className="send">{t('Search')}</button>
        {(applied || topic > 0) && <button type="button" className="btn" onClick={clear}>{t('Clear search')}</button>}
      </form>
      {error && <div className="state err" role="alert">{error}</div>}
      {!data && !error && <SkPage />}
      {data?.mode === 'category' && data.category && (
        <>
          <Crumbs items={[{ href: '#/kb', label: t('All Categories') }, ...(data.category.parent ? [{ href: `#/kb/cat/${data.category.parent}`, label: '…' }] : []), { label: data.category.name }]} />
          <p className="muted kbmeta">{data.category.type} · {t('Last Updated')} {data.category.updated}</p>
          {data.category.description && <div className="kbdesc kbintro" dangerouslySetInnerHTML={{ __html: data.category.description }} />}
          {data.category.children && data.category.children.length > 0 && <div className="kbgrid sub">{data.category.children.map(catCard)}</div>}
          {data.faqs && data.faqs.length > 0 ? faqRows(data.faqs) : !data.category.children?.length && <p className="muted">{t('Category does not have FAQs')}</p>}
        </>
      )}
      {data?.mode === 'search' && (data.faqs?.length ? faqRows(data.faqs) : <p className="muted">{t('The search did not match any FAQs.')}</p>)}
      {data?.mode === 'home' && (data.categories?.length ? (
        <div className="kbmain">
          <div className="kbgrid">{data.categories.map(catCard)}</div>
          {data.recent && data.recent.length > 0 && (
            <aside className="kbside" aria-label={t('Recently updated')}>
              <h2>{t('Recently updated')}</h2>
              <ul>{data.recent.map((f) => <li key={f.id}><a href={`#/kb/faq/${f.id}`}>{f.question}</a><small className="muted">{f.category ? f.category.name + ' · ' : ''}{f.updated}</small></li>)}</ul>
            </aside>
          )}
        </div>
      ) : <p className="muted">{t('NO FAQs found')}</p>)}
    </div>
  )
}

/* ---- one article ---- */
export function FaqView({ id }: { id: number }) {
  const { data, error, setData } = useLoad(() => fetchFaq(id), [id])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [ask, setAsk] = useState(false)
  async function act(a: 'publish' | 'unpublish' | 'delete') {
    if (!data) return
    setBusy(true); setErr('')
    try {
      const r = await faqAct(data.csrf, data.id, a)
      if (r.deleted) { location.hash = r.category ? `#/kb/cat/${r.category}` : '#/kb'; return }
      if (r.faq) setData(r.faq)
    } catch (e) { fail(e, setErr) } finally { setBusy(false); setAsk(false) }
  }
  const f: FaqPage | null = data
  return (
    <div className="users kb">
      {(error || err) && <div className="state err" role="alert">{error || err}</div>}
      {!f && !error && <SkPage />}
      {f && (
        <>
          <Crumbs items={[{ href: '#/kb', label: t('All Categories') }, ...(f.category ? [{ href: `#/kb/cat/${f.category.id}`, label: f.category.name }] : []), { label: f.question }]} />
          <div className="usershead">
            <h1>{f.question}</h1>
            <div className="toolbar">
              <a className="btn" href={faqPrintUrl(f.id)}>{t('Print')}</a>
              {f.can.manage && <a className="btn" href={`#/kb/faq/${f.id}/edit`}>{t('Edit FAQ')}</a>}
              {f.can.manage && <button className="btn" disabled={busy} onClick={() => act(f.ispublished ? 'unpublish' : 'publish')}>{f.ispublished ? t('Unpublish') : t('Publish')}</button>}
              {f.can.manage && <button className="btn danger" disabled={busy} onClick={() => setAsk(true)}>{t('Delete FAQ')}…</button>}
            </div>
          </div>
          <p className="muted"><span className={'badge ' + (f.published ? 'open' : 'closed')}>{f.visibility}</span> · {t('Last Updated')} {f.updated}{f.category && <> · {f.category.name} ({f.category.public ? t('Public') : t('Internal')})</>}</p>
          <div className="kbarticle thread-body" dangerouslySetInnerHTML={{ __html: f.html }} />
          {f.topics.length > 0 && <p><strong>{t('Help Topics')}:</strong> {f.topics.map((x) => x.name).join(', ')}</p>}
          {f.attachments.length > 0 && <div><strong>{t('Attachments')}:</strong><ul className="files">{f.attachments.map((a) => <li key={a.id}><a href={a.url} target="_blank" rel="noopener">📎 {a.name}</a> <small className="muted">{size(a.size)}</small></li>)}</ul></div>}
          {ask && (
            <Dialog title={t('Delete FAQ')} onClose={() => setAsk(false)}>
              <p>{t('Are you sure you want to DELETE this FAQ article?')}</p>
              <div className="dfoot">
                <button type="button" className="btn" onClick={() => setAsk(false)}>{t('Cancel')}</button>
                <button type="button" className="send danger" disabled={busy} onClick={() => act('delete')}>{t('Delete FAQ')}</button>
              </div>
            </Dialog>
          )}
        </>
      )}
    </div>
  )
}

/* attachments of an article or response: files it keeps, plus new ones */
function Files({ kept, onKept, picked, onPicked }: { kept: FileKeep[]; onKept: (k: FileKeep[]) => void; picked: File[]; onPicked: (f: File[]) => void }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <div className="dfield"><span>{t('Attachments')}</span>
      <ul className="files">
        {kept.map((k) => <li key={k.fileId}>📎 {k.name} <small className="muted">{size(k.size)}</small> <button type="button" className="link-btn" onClick={() => onKept(kept.filter((x) => x.fileId !== k.fileId))} aria-label={t('Remove')}>✕</button></li>)}
        {picked.map((f, i) => <li key={i}>📎 {f.name} <small className="muted">{size(f.size)}</small> <button type="button" className="link-btn" onClick={() => onPicked(picked.filter((_, j) => j !== i))} aria-label={t('Remove')}>✕</button></li>)}
      </ul>
      <input ref={input} type="file" multiple onChange={(e) => { onPicked([...picked, ...Array.from(e.target.files ?? [])]); if (input.current) input.current.value = '' }} />
    </div>
  )
}

/* tabs for the languages the knowledgebase is translated into; '' is the main language */
function LangTabs({ langs, lang, onLang }: { langs: Langs; lang: string; onLang: (l: string) => void }) {
  if (!langs.others.length) return null
  return (
    <div className="row" role="tablist" aria-label={t('Languages')}>
      {[{ code: '', name: langs.primary }, ...langs.others].map((l) => (
        <button key={l.code} type="button" role="tab" aria-selected={lang === l.code} className={'btn' + (lang === l.code ? ' on' : '')} onClick={() => onLang(l.code)}>{l.name}</button>
      ))}
    </div>
  )
}

/* ---- add or edit an article ---- */
export function FaqEdit({ id, cid }: { id?: number; cid?: number }) {
  const { data, error } = useLoad<FaqForm>(() => fetchFaqForm(id), [id])
  const [csrf, setCsrf] = useState('')
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')
  const [notes, setNotes] = useState('')
  const [category, setCategory] = useState(cid ?? 0)
  const [pub, setPub] = useState(1)
  const [topics, setTopics] = useState<number[]>([])
  const [kept, setKept] = useState<FileKeep[]>([])
  const [picked, setPicked] = useState<File[]>([])
  const [lang, setLang] = useState('')
  const [trans, setTrans] = useState<Record<string, { question: string; answer: string }>>({})
  const [ready, setReady] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => {
    fetchKb({}).then((d) => setCsrf(d.csrf)).catch(() => {})
  }, [])
  useEffect(() => {
    if (!data) return
    const v = data.values
    if (v) { setQuestion(v.question); setAnswer(v.answer); setNotes(v.notes); setCategory(v.category_id); setPub(v.ispublished); setTopics(v.topics); setKept(v.files); setTrans(v.trans) }
    else if (!cid && data.categories[0]) setCategory(data.categories[0].id)
    setReady(true)
  }, [data, cid])
  async function save() {
    setBusy(true); setErr('')
    try {
      const r = await saveFaq(csrf, { id, question, answer, notes, category_id: category, ispublished: pub, topics, keep: kept.map((k) => k.fileId), trans }, picked)
      location.hash = `#/kb/faq/${r.id}`
    } catch (e) { fail(e, setErr); setBusy(false) }
  }
  return (
    <div className="users kb">
      <Crumbs items={[{ href: '#/kb', label: t('All Categories') }, { label: id ? t('Update FAQ') : t('Add New FAQ') }]} />
      <div className="usershead"><h1>{id ? t('Update FAQ') : t('Add New FAQ')}</h1></div>
      {(error || err) && <div className="state err" role="alert">{error || err}</div>}
      {!ready && !error && <SkPage />}
      {ready && data && (
        <div className="kbform">
          <label className="dfield"><span>{t('Category Listing')} *</span>
            <select value={category} onChange={(e) => setCategory(Number(e.target.value))}>
              <option value={0}>{t('Select FAQ Category')}</option>
              {data.categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          <label className="dfield"><span>{t('Listing Type')} *</span>
            <select value={pub} onChange={(e) => setPub(Number(e.target.value))}>
              <option value={2}>{t('Featured (promote to front page)')}</option>
              <option value={1}>{t('Public')} {t('(publish)')}</option>
              <option value={0}>{t('Internal')} {t('(private)')}</option>
            </select>
          </label>
          {data.topics.length > 0 && (
            <label className="dfield"><span>{t('Help Topics')}</span>
              <select multiple size={Math.min(6, data.topics.length)} value={topics.map(String)} onChange={(e) => setTopics(Array.from(e.target.selectedOptions).map((o) => Number(o.value)))}>
                {data.topics.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
          )}
          <LangTabs langs={data.langs} lang={lang} onLang={setLang} />
          {lang === '' ? (
            <>
              <label className="dfield"><span>{t('Question')} *</span><input type="text" value={question} onChange={(e) => setQuestion(e.target.value)} /></label>
              <div className="dfield"><span>{t('Answer')} *</span><RichEditor key="main" initial={answer} onChange={setAnswer} placeholder={t('Answer')} label={t('Answer')} /></div>
            </>
          ) : (
            <>
              <label className="dfield"><span>{t('Question')}</span><input type="text" value={trans[lang]?.question ?? ''} onChange={(e) => setTrans({ ...trans, [lang]: { question: e.target.value, answer: trans[lang]?.answer ?? '' } })} /></label>
              <div className="dfield"><span>{t('Answer')}</span><RichEditor key={lang} initial={trans[lang]?.answer ?? ''} onChange={(h) => setTrans((cur) => ({ ...cur, [lang]: { question: cur[lang]?.question ?? '', answer: h } }))} placeholder={t('Answer')} label={t('Answer')} /></div>
            </>
          )}
          <Files kept={kept} onKept={setKept} picked={picked} onPicked={setPicked} />
          <label className="dfield"><span>{t('Internal Notes')}</span><textarea rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} /></label>
          <div className="dfoot">
            <a className="btn" href={id ? `#/kb/faq/${id}` : cid ? `#/kb/cat/${cid}` : '#/kb'}>{t('Cancel')}</a>
            <button type="button" className="send" disabled={busy || !question.trim() || !category} onClick={save}>{busy ? t('Working…') : id ? t('Save Changes') : t('Add FAQ')}</button>
          </div>
        </div>
      )}
    </div>
  )
}

/* ---- categories ---- */
function CatDialog({ id, csrf, onClose, onSaved }: { id?: number; csrf: string; onClose: () => void; onSaved: (id: number) => void }) {
  const { data, error } = useLoad<CatForm>(() => fetchCat(id), [id])
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [notes, setNotes] = useState('')
  const [pub, setPub] = useState(1)
  const [pid, setPid] = useState(0)
  const [lang, setLang] = useState('')
  const [trans, setTrans] = useState<Record<string, { name: string; description: string }>>({})
  const [ready, setReady] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => {
    if (!data) return
    const v = data.values
    if (v) { setName(v.name); setDesc(v.description); setNotes(v.notes); setPub(v.ispublic); setPid(v.pid); setTrans(v.trans) }
    setReady(true)
  }, [data])
  async function save() {
    setBusy(true); setErr('')
    try { onSaved((await saveCat(csrf, { id, name, ispublic: pub, pid, description: desc, notes, trans })).id) } catch (e) { fail(e, setErr); setBusy(false) }
  }
  return (
    <Dialog title={id ? t('Update Category') : t('Add New Category')} onClose={onClose}>
      {(error || err) && <p className="error" role="alert">{error || err}</p>}
      {!ready && !error && <SkPage />}
      {ready && data && (
        <>
          <label className="dfield"><span>{t('Category Type')} *</span>
            <select value={pub} onChange={(e) => setPub(Number(e.target.value))}>
              <option value={2}>{t('Featured')} {t('(on front-page sidebar)')}</option>
              <option value={1}>{t('Public')} {t('(publish)')}</option>
              <option value={0}>{t('Private')} {t('(internal)')}</option>
            </select>
          </label>
          <label className="dfield"><span>{t('Parent Category')}</span>
            <select value={pid} onChange={(e) => setPid(Number(e.target.value))}>
              <option value={0}>— {t('Top-Level Category')} —</option>
              {data.parents.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
          <LangTabs langs={data.langs} lang={lang} onLang={setLang} />
          {lang === '' ? (
            <>
              <label className="dfield"><span>{t('Category Name')} *</span><input type="text" value={name} onChange={(e) => setName(e.target.value)} /></label>
              <div className="dfield"><span>{t('Category Description')} *</span><RichEditor key="main" initial={desc} onChange={setDesc} placeholder={t('Category Description')} label={t('Category Description')} /></div>
            </>
          ) : (
            <>
              <label className="dfield"><span>{t('Category Name')}</span><input type="text" value={trans[lang]?.name ?? ''} onChange={(e) => setTrans({ ...trans, [lang]: { name: e.target.value, description: trans[lang]?.description ?? '' } })} /></label>
              <div className="dfield"><span>{t('Category Description')}</span><RichEditor key={lang} initial={trans[lang]?.description ?? ''} onChange={(h) => setTrans((cur) => ({ ...cur, [lang]: { name: cur[lang]?.name ?? '', description: h } }))} placeholder={t('Category Description')} label={t('Category Description')} /></div>
            </>
          )}
          <label className="dfield"><span>{t('Internal Notes')}</span><textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></label>
        </>
      )}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !ready || !name.trim()} onClick={save}>{busy ? t('Working…') : id ? t('Save Changes') : t('Add Category')}</button>
      </div>
    </Dialog>
  )
}

export function Categories({ edit }: { edit?: number }) {
  const [sort, setSort] = useState('name')
  const [dir, setDir] = useState<'asc' | 'desc'>('asc')
  const { data, error, reload } = useLoad(() => fetchCats({ sort, dir }), [sort, dir])
  const [picked, setPicked] = useState<number[]>([])
  const [note, setNote] = useState('')
  const [err, setErr] = useState('')
  const [dlg, setDlg] = useState<null | 'new' | 'delete'>(null)
  const rows: CatRow[] = data?.rows ?? []
  const allOn = rows.length > 0 && rows.every((r) => picked.includes(r.id))
  const sortBy = (k: string) => { if (k === sort) setDir(dir === 'asc' ? 'desc' : 'asc'); else { setSort(k); setDir('asc') } }
  async function run(a: 'public' | 'private' | 'delete') {
    if (!data) return
    setDlg(null); setErr('')
    try { const r = await catAct(data.csrf, a, picked); setNote(r.failed ? t('Not all selected items were updated') : t('Successfully updated the selected categories')); setPicked([]); reload() } catch (e) { fail(e, setErr) }
  }
  const cols: [string, string][] = [['name', t('Name')], ['type', t('Type')], ['faqs', t('FAQs')], ['updated', t('Last Updated')]]
  return (
    <div className="users kb">
      <div className="usershead">
        <h1>{t('FAQ Categories')}{data && <span className="count">({rows.length})</span>}</h1>
        <div className="toolbar">
          <button className="btn" onClick={() => setDlg('new')}>＋ {t('Add New Category')}</button>
          <button className="btn" disabled={!picked.length} onClick={() => run('public')}>{t('Make Public')}</button>
          <button className="btn" disabled={!picked.length} onClick={() => run('private')}>{t('Make Private')}</button>
          <button className="btn danger" disabled={!picked.length} onClick={() => setDlg('delete')}>{t('Delete')}…</button>
        </div>
      </div>
      {note && <div className="state ok" role="status">{note} <button className="link-btn" onClick={() => setNote('')} aria-label={t('Close')}>✕</button></div>}
      {(error || err) && <div className="state err" role="alert">{error || err}</div>}
      <table className="utable">
        <thead><tr>
          <th className="ck"><input type="checkbox" aria-label={t('Select all')} checked={allOn} onChange={() => setPicked(allOn ? [] : rows.map((r) => r.id))} /></th>
          {cols.map(([k, l]) => <th key={k} aria-sort={sort === k ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}><button onClick={() => sortBy(k)}>{l} <span aria-hidden="true">{sort === k ? (dir === 'asc' ? '▲' : '▼') : '↕'}</span></button></th>)}
        </tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className={picked.includes(r.id) ? 'on' : ''}>
              <td className="ck"><input type="checkbox" aria-label={r.fullName} checked={picked.includes(r.id)} onChange={() => setPicked(picked.includes(r.id) ? picked.filter((i) => i !== r.id) : [...picked, r.id])} /></td>
              <td><a href={`#/kb/categories/${r.id}`}>{r.fullName}</a></td>
              <td>{r.type}</td>
              <td>{r.faqs > 0 ? <a href={`#/kb/cat/${r.id}`}>{r.faqs}</a> : 0}</td>
              <td>{r.updated}</td>
            </tr>
          ))}
          {data && rows.length === 0 && <tr><td colSpan={5} className="muted empty-row">{t('No FAQ categories found!')}</td></tr>}
          {!data && !error && <SkRows cols={5} />}
        </tbody>
      </table>
      {data && (dlg === 'new' || edit !== undefined) && <CatDialog id={edit} csrf={data.csrf} onClose={() => { setDlg(null); if (edit !== undefined) location.hash = '#/kb/categories' }} onSaved={() => { setDlg(null); setNote(t('Category saved')); reload(); if (edit !== undefined) location.hash = '#/kb/categories' }} />}
      {dlg === 'delete' && (
        <Dialog title={t('Delete')} onClose={() => setDlg(null)}>
          <p>{t('Are you sure you want to DELETE the selected categories and all their FAQs? This cannot be undone.')} <small className="muted">({picked.length})</small></p>
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDlg(null)}>{t('Cancel')}</button>
            <button type="button" className="send danger" onClick={() => run('delete')}>{t('Delete')}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}

/* ---- canned responses ---- */
function CannedDialog({ id, csrf, onClose, onSaved }: { id?: number; csrf: string; onClose: () => void; onSaved: () => void }) {
  const { data, error } = useLoad<CannedForm>(() => fetchCannedForm(id), [id])
  const [title, setTitle] = useState('')
  const [response, setResponse] = useState('')
  const [notes, setNotes] = useState('')
  const [enabled, setEnabled] = useState(1)
  const [dept, setDept] = useState(0)
  const [kept, setKept] = useState<FileKeep[]>([])
  const [picked, setPicked] = useState<File[]>([])
  const [ready, setReady] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => {
    if (!data) return
    const v = data.values
    if (v) { setTitle(v.title); setResponse(v.response); setNotes(v.notes); setEnabled(v.isenabled); setDept(v.dept_id); setKept(v.files) }
    setReady(true)
  }, [data])
  async function save() {
    setBusy(true); setErr('')
    try { await saveCanned(csrf, { id, title, response, notes, isenabled: enabled, dept_id: dept, keep: kept.map((k) => k.fileId) }, picked); onSaved() } catch (e) { fail(e, setErr); setBusy(false) }
  }
  return (
    <Dialog title={id ? t('Update Canned Response') : t('Add New Canned Response')} onClose={onClose}>
      {(error || err) && <p className="error" role="alert">{error || err}</p>}
      {!ready && !error && <SkPage />}
      {ready && data && (
        <>
          <label className="dfield"><span>{t('Status')}</span>
            <select value={enabled} onChange={(e) => setEnabled(Number(e.target.value))}><option value={1}>{t('Active')}</option><option value={0}>{t('Disabled')}</option></select>
          </label>
          <label className="dfield"><span>{t('Department')}</span>
            <select value={dept} onChange={(e) => setDept(Number(e.target.value))}><option value={0}>— {t('All Departments')} —</option>{data.depts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
          </label>
          <label className="dfield"><span>{t('Title')} *</span><input type="text" value={title} onChange={(e) => setTitle(e.target.value)} /></label>
          <div className="dfield"><span>{t('Canned Response')} *</span><RichEditor initial={response} onChange={setResponse} placeholder={t('Canned Response')} label={t('Canned Response')} /></div>
          <Files kept={kept} onKept={setKept} picked={picked} onPicked={setPicked} />
          <label className="dfield"><span>{t('Internal Notes')}</span><textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></label>
        </>
      )}
      <div className="dfoot">
        <button type="button" className="btn" onClick={onClose}>{t('Cancel')}</button>
        <button type="button" className="send" disabled={busy || !ready || !title.trim()} onClick={save}>{busy ? t('Working…') : id ? t('Save Changes') : t('Add Response')}</button>
      </div>
    </Dialog>
  )
}

export function CannedList({ edit }: { edit?: number }) {
  const [sort, setSort] = useState('title')
  const [dir, setDir] = useState<'asc' | 'desc'>('asc')
  const { data, error, reload } = useLoad(() => fetchCannedList({ sort, dir }), [sort, dir])
  const [picked, setPicked] = useState<number[]>([])
  const [note, setNote] = useState('')
  const [err, setErr] = useState('')
  const [dlg, setDlg] = useState<null | 'new' | 'delete'>(null)
  const rows: CannedRow[] = data?.rows ?? []
  const allOn = rows.length > 0 && rows.every((r) => picked.includes(r.id))
  const sortBy = (k: string) => { if (k === sort) setDir(dir === 'asc' ? 'desc' : 'asc'); else { setSort(k); setDir('asc') } }
  async function run(a: 'enable' | 'disable' | 'delete') {
    if (!data) return
    setDlg(null); setErr('')
    try { const r = await cannedAct(data.csrf, a, picked); setNote(r.failed ? t('Not all selected items were updated') : t('Successfully updated the selected canned responses')); setPicked([]); reload() } catch (e) { fail(e, setErr) }
  }
  const cols: [string, string][] = [['title', t('Title')], ['status', t('Status')], ['dept', t('Department')], ['updated', t('Last Updated')]]
  return (
    <div className="users kb">
      <div className="usershead">
        <h1>{t('Canned Responses')}{data && <span className="count">({rows.length})</span>}</h1>
        <div className="toolbar">
          <button className="btn" onClick={() => setDlg('new')}>＋ {t('Add New Canned Response')}</button>
          <button className="btn" disabled={!picked.length} onClick={() => run('enable')}>{t('Enable')}</button>
          <button className="btn" disabled={!picked.length} onClick={() => run('disable')}>{t('Disable')}</button>
          <button className="btn danger" disabled={!picked.length} onClick={() => setDlg('delete')}>{t('Delete')}…</button>
        </div>
      </div>
      {note && <div className="state ok" role="status">{note} <button className="link-btn" onClick={() => setNote('')} aria-label={t('Close')}>✕</button></div>}
      {(error || err) && <div className="state err" role="alert">{error || err}</div>}
      <table className="utable">
        <thead><tr>
          <th className="ck"><input type="checkbox" aria-label={t('Select all')} checked={allOn} onChange={() => setPicked(allOn ? [] : rows.map((r) => r.id))} /></th>
          {cols.map(([k, l]) => <th key={k} aria-sort={sort === k ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}><button onClick={() => sortBy(k)}>{l} <span aria-hidden="true">{sort === k ? (dir === 'asc' ? '▲' : '▼') : '↕'}</span></button></th>)}
        </tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className={picked.includes(r.id) ? 'on' : ''}>
              <td className="ck"><input type="checkbox" aria-label={r.title} checked={picked.includes(r.id)} onChange={() => setPicked(picked.includes(r.id) ? picked.filter((i) => i !== r.id) : [...picked, r.id])} /></td>
              <td><a href={`#/kb/canned/${r.id}`}>{r.title}</a>{r.files > 0 && <span title={t('Attachments')}> 📎</span>}</td>
              <td>{r.enabled ? t('Active') : <span className="badge closed">{t('Disabled')}</span>}</td>
              <td>{r.department}</td>
              <td>{r.updated}</td>
            </tr>
          ))}
          {data && rows.length === 0 && <tr><td colSpan={5} className="muted empty-row">{t('NO canned responses found!')}</td></tr>}
          {!data && !error && <SkRows cols={5} />}
        </tbody>
      </table>
      {data && (dlg === 'new' || edit !== undefined) && <CannedDialog id={edit} csrf={data.csrf} onClose={() => { setDlg(null); if (edit !== undefined) location.hash = '#/kb/canned' }} onSaved={() => { setDlg(null); setNote(t('Canned response saved')); reload(); if (edit !== undefined) location.hash = '#/kb/canned' }} />}
      {dlg === 'delete' && (
        <Dialog title={t('Delete')} onClose={() => setDlg(null)}>
          <p>{t('Are you sure you want to DELETE the selected canned responses? This cannot be undone.')} <small className="muted">({picked.length})</small></p>
          <div className="dfoot">
            <button type="button" className="btn" onClick={() => setDlg(null)}>{t('Cancel')}</button>
            <button type="button" className="send danger" onClick={() => run('delete')}>{t('Delete')}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
