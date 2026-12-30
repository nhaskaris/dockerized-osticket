import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { t } from './i18n'
import { ApiError, get, go, post, url, type FormField, type Group } from './capi'
import { Attach, Errors, Field, Message, Raw, Spinner, startValues, useNotify, useSession } from './PortalUi'
import { useChallenge } from './Challenge'

type Info = {
  topics: { id: number; name: string }[]; need: null | 'login' | 'lookup'; contact: FormField[]; captcha: boolean; richText: boolean
  defaultTopic: number; files: { enabled: boolean; max: number; types: string[] }; captchaUrl?: string
}
type TopicForm = { groups: Group[]; subject: FormField | null; message: FormField | null }
type Values = Record<string, string | boolean | string[]>

const SEP = ' / '

export function OpenTicket() {
  const sess = useSession()
  const [info, setInfo] = useState<Info | null>(null)
  const [topic, setTopic] = useState(0)
  const [path, setPath] = useState<string[]>([])
  const [search, setSearch] = useState('')
  const [form, setForm] = useState<TopicForm | null>(null)
  const [vals, setVals] = useState<Values>({})
  const [html, setHtml] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [captcha, setCaptcha] = useState('')
  const [captchaN, setCaptchaN] = useState(0)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<{ number: string; html: string } | null>(null)
  const notify = useNotify()
  const check = useChallenge('guest_ticket')

  useEffect(() => {
    get<Info>('openinfo').then((x) => {
      if (x.need) { location.href = url(x.need === 'lookup' ? 'view.php' : 'login.php'); return }
      setInfo(x)
      setVals(startValues(x.contact))
    }).catch((e) => setMessage(e.message))
  }, [])

  useEffect(() => {
    if (!topic) { setForm(null); return }
    let live = true
    get<TopicForm>('topicform', { id: topic }).then((x) => {
      if (!live) return
      setForm(x)
      // what was typed stays when the topic changes
      setVals((v) => ({ ...startValues([...x.groups.flatMap((g) => g.fields), ...(x.subject ? [x.subject] : [])]), ...v }))
    }).catch((e) => { if (live) { setForm(null); setMessage(e.message) } })
    return () => { live = false }
  }, [topic])

  const names = useMemo(() => Object.fromEntries((info?.topics ?? []).map((x) => [x.id, x.name])), [info])
  if (message && !info) return <div className="msg-page"><p>{message}</p></div>
  if (!info) return <Spinner />
  if (done !== null)
    return (
      <div className="thanks" ref={(el) => { if (el) document.body.scrollTo({ top: 0, behavior: 'instant' }) }}>
        <svg className="thanks-check" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
        <h1 role="status">{t('Support ticket request created')}</h1>
        {done.number && <p className="thanks-number">{t('Ticket Number')}<strong>{done.number}</strong></p>}
        {done.html && <Raw className="thanks-body thread-body" html={done.html} />}
        <div className="thanks-actions">
          <a className="btn-primary" href={url('view.php')}>{t('Check Ticket Status')}</a>
          <a className="btn-secondary" href={url('open.php')}>{t('Open a New Ticket')}</a>
        </div>
      </div>
    )

  // the help topics are a tree: "Parent / Child"
  const level = info.topics.filter((x) => (path.length ? x.name.startsWith(path.join(SEP) + SEP) && x.name.split(SEP).length === path.length + 1 : !x.name.includes(SEP)))
  const q = search.trim().toLowerCase()
  const cards = q ? info.topics.filter((x) => x.name.toLowerCase().includes(q)) : level
  const hasChildren = (name: string) => info.topics.some((x) => x.name.startsWith(name + SEP))
  // moving to another category drops the chosen topic and its form; what was typed stays
  const browse = (next: string[]) => { setPath(next); setTopic(0); setErrors({}); setMessage('') }
  const pick = (x: { id: number; name: string }) => {
    if (hasChildren(x.name)) { browse(x.name.split(SEP)); setSearch(''); return }
    setTopic(x.id)
  }
  const set = (k: string, v: string | boolean | string[]) => setVals((p) => ({ ...p, [k]: v }))

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!topic) { setMessage(t('Select a Help Topic')); return }
    if (!html.replace(/<[^>]*>/g, '').trim()) { notify('err', t('Message cannot be empty. Please enter a message before submitting.')); return }
    setBusy(true); setErrors({}); setMessage('')
    // the contact fields and the ticket's own fields by id; the built-in ones also by name
    const fields: Values = { ...vals }
    for (const f of [...info.contact, ...(form?.subject ? [form.subject] : [])])
      if (['email', 'name', 'phone', 'subject'].includes(f.name)) fields[f.name] = String(vals[f.id] ?? '')
    try {
      const r = await post<{ id: number; number: string; signedIn: boolean; thanks?: string }>('open', { topicId: topic, fields, contactIds: info.contact.map((f) => f.id), [info.richText ? 'html' : 'text']: html, captcha, challenge: check.token() }, files)
      if (r.signedIn) { go(url(`tickets.php?id=${r.id}`)); return }
      setDone({ number: r.number, html: r.thanks ?? '' })
    } catch (x) {
      if (x instanceof ApiError) {
        // errors come keyed by field id or name: show them at the fields
        setErrors(x.errors); setMessage(x.message)
        setCaptchaN(captchaN + 1)
        check.reset()
      } else setMessage(t('Something went wrong'))
    } finally { setBusy(false) }
  }
  const err = (f: FormField) => errors[f.id] || errors[f.name]
  const topLevelErrors = Object.fromEntries(Object.entries(errors).filter(([k]) => ![...info.contact, ...(form?.groups.flatMap((g) => g.fields) ?? []), ...(form?.subject ? [form.subject] : [])].some((f) => f.id === k || f.name === k)))

  return (
    <div id="open-ticket-app">
      <Errors errors={topLevelErrors} message={message} />
      <form id="ticketForm" onSubmit={submit}>
        <div className="modern-card">
          <div className="card-title"><div className="step-number">1</div>{t('Contact Information')}</div>
          <div className="form-section">
            {sess.user
              ? <div className="static-val"><i className="icon-user" /> <strong>{sess.user.name}</strong> &lt;{sess.user.email}&gt;</div>
              : <div className="user-fields">{info.contact.map((f) => <Field key={f.id} f={f} value={vals[f.id]} error={err(f)} onChange={(v) => set(f.id, v)} />)}</div>}
          </div>
        </div>
        <div className="modern-card">
          <div className="card-title"><div className="step-number">2</div><span id="topic-title">{topic ? names[topic] : t('Help Topic')}</span></div>
          <div className="form-section">
            <div className="search-box-container">
              <i className="icon-search search-icon" />
              <input type="text" id="topic-search" className="form-control search-input" placeholder={t('Search for a topic (e.g. Printer, Login)...')} value={search} onChange={(e) => setSearch(e.target.value)} />
            </div>
            {!q && (
              <div id="topic-breadcrumb" className="breadcrumb-nav">
                <span className={`breadcrumb-item${path.length ? '' : ' active'}`} onClick={() => browse([])}>{t('All Categories')}</span>
                {path.map((p, i) => <span key={p + i} className={`breadcrumb-item${i === path.length - 1 ? ' active' : ''}`} onClick={() => browse(path.slice(0, i + 1))}> / {p}</span>)}
              </div>
            )}
            <div id="topic-cards-container" className="topic-grid">
              {cards.length === 0 && <div className="no-results">{t('No topics found matching')} "{search}"</div>}
              {cards.map((x) => {
                const parent = hasChildren(x.name)
                return (
                  <div key={x.id} className={`topic-card${parent ? '' : ' selectable'}${topic === x.id ? ' active' : ''}`} onClick={() => pick(x)}>
                    <div className="card-content"><i className={parent ? 'icon-folder-open' : 'icon-file-text-alt'} /><span>{q ? x.name : x.name.split(SEP).pop()}</span></div>
                  </div>
                )
              })}
            </div>
            {topic > 0 && form && (
              <div id="dynamic-form" style={{ marginTop: 20 }}>
                {form.subject && <Field f={form.subject} value={vals[form.subject.id]} error={err(form.subject)} onChange={(v) => set(form.subject!.id, v)} />}
                <div className={`form-group${errors.message || (form.message && errors[form.message.id]) ? ' has-error' : ''}`}>
                  <label className="required">{form.message?.label ?? t('Message')}</label>
                  <Message rich={info.richText} html={html} onChange={setHtml} label={form.message?.label ?? t('Message')} placeholder={form.message?.hint ?? ''} />
                  {(errors.message || (form.message && errors[form.message.id])) && <div className="error-text">{errors.message || errors[form.message!.id]}</div>}
                </div>
                {info.files.enabled && <Attach files={files} setFiles={setFiles} max={info.files.max} types={info.files.types} />}
                {form.groups.map((g) => (
                  <div key={g.fields[0]?.id ?? g.title} className="form-section">
                    <h3>{g.title}</h3>
                    {g.fields.map((f) => <Field key={f.id} f={f} value={vals[f.id]} error={err(f)} onChange={(v) => set(f.id, v)} />)}
                  </div>
                ))}
                {info.captcha && (
                  <div className={`form-group${errors.captcha ? ' has-error' : ''}`}>
                    <label className="required">{t('CAPTCHA Text')}</label>
                    <div><img src={`${info.captchaUrl ?? url('captcha.php')}?${captchaN}`} alt="" /></div>
                    <input className="form-control" type="text" value={captcha} autoComplete="off" onChange={(e) => setCaptcha(e.target.value)} />
                    {errors.captcha && <div className="error-text">{errors.captcha}</div>}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
        {!sess.user && check.widget}
        {busy ? <div className="sendbar" role="progressbar" aria-label={t('Working…')} /> : (
          <div className="form-actions" style={{ marginTop: 20 }}>
            <button type="submit" className="btn-primary" disabled={!topic}>{t('Create Ticket')}</button>{' '}
            <button type="reset" className="btn-secondary" onClick={() => { setHtml(''); setFiles([]); setTopic(0); setPath([]); setSearch(''); setErrors({}); setMessage('') }}>{t('Reset')}</button>
          </div>
        )}
      </form>
    </div>
  )
}
