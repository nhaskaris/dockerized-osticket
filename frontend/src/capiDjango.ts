// The support portal's routes on /api/v1/portal, answering in the shapes the portal screens read.
import { t } from './i18n'
import { ApiError, url, type FormField, type Group, type Session } from './capi'

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any
type Params = Record<string, string | number | undefined>

const BASE = '/api/v1/portal'
const SIGN_OUT = '#sign-out'

const cookie = (name: string) => decodeURIComponent(document.cookie.split('; ').find((c) => c.startsWith(name + '='))?.slice(name.length + 1) ?? '')

export async function call(method: string, path: string, body?: unknown): Promise<Any> {
  const form = body instanceof FormData
  const res = await fetch(BASE + path, {
    method, credentials: 'same-origin', cache: 'no-store',
    headers: { Accept: 'application/json', ...(body !== undefined && !form ? { 'Content-Type': 'application/json' } : {}), ...(method === 'GET' ? {} : { 'X-CSRFToken': cookie('csrftoken') }) },
    body: body === undefined ? undefined : form ? body : JSON.stringify(body),
  })
  const data = res.status === 204 ? {} : await res.json().catch(() => null)
  if (!res.ok || data === null) {
    const errors = Object.fromEntries(Object.entries((data?.errors ?? {}) as Record<string, string[] | string>).map(([k, v]) => [k, ([] as string[]).concat(v).join(' ')]))
    throw new ApiError(res.status, t(data?.detail ?? res.statusText), errors)
  }
  return data
}

let lang = 'en-US'
const date = (v: string | null) => (v ? new Date(v).toLocaleDateString(lang, { dateStyle: 'medium' }) : '')
const dateTime = (v: string | null) => (v ? new Date(v).toLocaleString(lang, { dateStyle: 'medium', timeStyle: 'short' }) : '')
const languageName = (code: string) => {
  const tag = code.replace('_', '-')
  try { return new Intl.DisplayNames([tag], { type: 'language' }).of(tag) ?? code } catch { return code }
}
const languageList = (l: { primary: string; others: string[] }) => (l.others.length ? [l.primary, ...l.others].map((code) => ({ code, name: languageName(code) })) : [])

// upload fields inside forms have no control on these screens
const formFields = (list: Any[] | undefined): FormField[] => (list ?? []).filter((f) => f.kind !== 'files').map((f) => ({
  id: f.key, name: f.name ?? '', label: f.label, hint: f.hint ?? '', kind: f.kind === 'other' ? 'text' : f.kind, required: !!f.required,
  choices: f.choices ?? [], multi: !!f.multi, time: !!f.time, error: '', locked: f.editable === false,
  value: f.kind === 'bool' ? !!f.value : f.multi ? String(f.value ?? '').split(',').filter(Boolean) : String(f.value ?? ''),
}))

// the fields of the form last drawn, to tell the built-in ones (subject, name, e-mail) from the rest when it is sent
let known: FormField[] = []
const remember = (fields: FormField[]) => { known = [...known.filter((k) => !fields.some((f) => f.id === k.id)), ...fields] }
function split(sent: Record<string, unknown>, names: string[]) {
  const own: Record<string, string> = {}, rest: Record<string, unknown> = {}
  const builtin = new Map(known.filter((f) => names.includes(f.name)).map((f) => [f.id, f.name]))
  for (const [key, value] of Object.entries(sent)) {
    const name = builtin.get(key) ?? (names.includes(key) ? key : '')
    if (name) own[name] = String(value ?? '')
    else if (/^\d+$/.test(key)) rest[key] = value
  }
  return { own, rest }
}

async function session(): Promise<Session> {
  const d = await call('GET', '/session')
  lang = (d.language || 'en_US').replace('_', '-')
  const u = d.user
  let tickets = 0
  if (u && !u.guest && !u.must_change_password) {
    const list = await call('GET', '/tickets').catch(() => null)
    tickets = (list?.open ?? 0) + (list?.closed ?? 0)
  }
  return {
    offline: d.offline, title: d.title, company: d.company, logo: d.logo, headerColor: d.header_color, footerColor: d.footer_color, csrf: d.csrf,
    user: u ? { name: u.name, email: u.email, guest: u.guest, ticketId: u.ticket_id ?? 0, tickets, mustChangePassword: u.must_change_password, logout: SIGN_OUT } : null,
    lang: d.language, rtl: false, langs: languageList(d.languages), nav: d.nav, registration: d.registration,
    registrationOpen: ['public', 'auto'].includes(d.registration), loginRequired: d.login_required, allowReset: d.allow_reset,
    verifyEmail: d.verify_email, poweredBy: 'https://osticket.com',
  }
}

document.addEventListener('click', (e) => {
  if (!(e.target as Element).closest?.(`a[href="${SIGN_OUT}"]`)) return
  e.preventDefault()
  void call('DELETE', '/sessions').finally(() => { location.href = url('index.php') })
})

const ticketPage = (d: Any) => ({
  id: d.id, number: d.number, subject: d.subject, status: d.status, state: d.state, dept: d.department, created: dateTime(d.created),
  name: d.name, email: d.email, phone: d.phone, sections: d.sections,
  thread: d.thread.map((e: Any) => (e.kind === 'event' ? { ...e, created: dateTime(e.created) } : { ...e, avatar: null, created: dateTime(e.created) })),
  canReply: d.can_reply, reopens: d.reopens, closedFinal: d.closed_final, mergedInto: d.merged_into, canEdit: d.can_edit,
  pdf: `${BASE}/tickets/${d.id}/print`, richText: d.rich_text, offerAccount: d.offer_account,
  files: { enabled: true, max: d.files.max, types: d.files.types },
})

const issueRow = (i: Any) => ({
  id: i.id, title: i.title, stage: i.stage, severity: i.severity, stageLabel: t(i.stage_label), severityLabel: t(i.severity_label),
  services: i.services, update: i.update, updated: dateTime(i.updated), resolved: dateTime(i.resolved),
})

async function status(p: Params) {
  const q = new URLSearchParams()
  if (p.id) q.set('id', String(p.id))
  if (p.range) q.set('range', String(p.range))
  const d = await call('GET', `/status?${q}`)
  if (d.issue) return {
    view: 'issue', flash: null, subscribe: d.can_subscribe, issue: { ...issueRow(d.issue), created: dateTime(d.issue.created) },
    updates: d.updates.map((u: Any) => ({ stage: u.stage, stageLabel: t(u.stage_label), body: u.body, created: dateTime(u.created) })),
  }
  return {
    view: 'overview', flash: d.flash ? { type: d.flash.type, text: t(d.flash.text) } : null, overall: d.overall, range: d.range, updated: d.updated ?? '',
    ago: d.updated ? Math.max(0, Math.round((Date.now() - new Date(d.updated).getTime()) / 1000)) : 0,
    health: d.health.map((h: Any) => ({ day: date(h.day), level: h.level })),
    services: d.services.map((s: Any) => ({ ...s, stateLabel: t(s.state_label), issues: s.issues.map((i: Any) => ({ ...i, stageLabel: t(i.stage_label) })) })),
    serviceChoices: d.services.map((s: Any) => ({ id: s.id, name: s.name })),
    active: d.active.map(issueRow), history: d.history.map(issueRow),
  }
}

const groups = (list: Any[]): Group[] => list.map((g) => ({ title: g.title, fields: formFields(g.fields) })).filter((g) => g.fields.length)

const GET: Record<string, (p: Params) => Promise<Any>> = {
  session,
  home: () => call('GET', ''),
  page: (p) => call('GET', `/pages/${p.slug}`),
  kb: () => call('GET', '/kb'),
  kbsearch: (p) => call('GET', `/kb/faqs?${new URLSearchParams(Object.entries({ q: p.q, category: p.cid, topic: p.topicId }).filter(([, v]) => v).map(([k, v]) => [k, String(v)]))}`),
  kbcat: async (p) => { const d = await call('GET', `/kb/categories/${p.cid}`); return { ...d, hasChildren: d.has_children } },
  faq: async (p) => { const d = await call('GET', `/kb/faqs/${p.id}`); return { ...d, updated: date(d.updated) } },
  status,
  statuschallenge: async () => ({ challenge: '' }),
  tickets: async (p) => {
    const q = new URLSearchParams()
    for (const [k, v] of Object.entries(p)) if (v) q.set(k === 'p' ? 'page' : k, String(v))
    const d = await call('GET', `/tickets?${q}`)
    if (d.guest_ticket) return { guestTicket: d.guest_ticket }
    return {
      rows: d.results.map((r: Any) => ({ id: r.id, number: r.number, date: date(r.created), status: r.status, state: r.state, subject: r.subject, dept: r.department, unread: r.unread, collab: r.collaborator })),
      total: d.total, page: d.page, pages: d.pages, limit: d.page_size, open: d.open, closed: d.closed, status: d.status, sort: d.sort, order: d.order, topics: d.topics,
    }
  },
  ticket: async (p) => ticketPage(await call('GET', `/tickets/${p.id}`)),
  ticketedit: async (p) => {
    const d = await call('GET', `/tickets/${p.id}`)
    return { number: d.number, groups: groups([{ title: t('Ticket Details'), fields: d.edit_fields }]) }
  },
  openinfo: async () => {
    const d = await call('GET', '/tickets/create-options')
    const contact = formFields(d.contact)
    remember(contact)
    return {
      topics: d.topics, need: d.need || null, contact, captcha: d.captcha, richText: d.rich_text, defaultTopic: d.default_topic,
      files: { enabled: true, max: d.files.max, types: d.files.types }, captchaUrl: `${BASE}/tickets/captcha`,
    }
  },
  topicform: async (p) => {
    const d = await call('GET', `/help-topics/${p.id}/form`)
    const subject = d.subject ? formFields([d.subject])[0]! : null
    if (subject) remember([subject])
    const message = d.message ? { id: d.message.key, name: 'message', label: d.message.label, hint: d.message.hint ?? '' } : null
    return { groups: groups(d.groups), subject, message }
  },
  logininfo: async () => {
    const d = await call('GET', '/sessions/config')
    const escape = (s: string) => s.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`)
    return { title: d.title, body: d.html, message: '', challenge: '', lookupOnly: d.lookup_only, external: d.external.map((x: Any) => `<a href="${escape(x.start)}">${escape(t('Sign in with %s', x.name))}</a>`) }
  },
  register: async () => {
    const s = await call('GET', '/session')
    if (s.user && !s.user.guest) return { registered: true }
    const d = await call('GET', '/accounts')
    const fields = formFields(d.fields)
    remember(fields)
    return { fields, zones: d.zones, import: null }
  },
  profile: async () => {
    const d = await call('GET', '/me')
    const shown = groups(d.groups)
    remember(shown.flatMap((g) => g.fields))
    return {
      groups: shown, zones: d.zones, timezone: d.timezone, lang: d.lang, langs: languageList(d.languages), canPassword: d.can_change_password,
      needsCurrent: true, canChangeEmail: d.can_change_email, pendingEmail: d.pending_email,
    }
  },
}

/** What a mailed reset or activation link needs; the PHP page never asked. */
export async function resetInfo(token: string) {
  const d = await call('GET', `/password-resets/${encodeURIComponent(token)}`)
  return { needsPassword: !!d.needs_password }
}

const list = (message: string) => () => ({ ok: true, message })

async function open(data: Any, files: File[]) {
  const { own, rest } = split(data.fields, ['subject', 'name', 'email'])
  const contactIds = new Set(known.filter((f) => f.name && !['subject', 'name', 'email'].includes(f.name) && data.contactIds?.includes(f.id)).map((f) => f.id))
  const contact = Object.fromEntries(Object.entries(rest).filter(([k]) => contactIds.has(k)))
  const fields = Object.fromEntries(Object.entries(rest).filter(([k]) => !contactIds.has(k)))
  const body: Record<string, unknown> = { topic_id: data.topicId || 0, subject: own.subject ?? '', name: own.name ?? '', email: own.email ?? '', contact, fields, captcha: data.captcha ?? '', challenge: data.challenge ?? '' }
  if (data.html !== undefined) body.html = data.html
  else body.text = data.text ?? ''
  try {
    const d = await call('POST', '/tickets', withFiles(body, files))
    return { id: d.id, signedIn: d.signed_in, thanks: d.thanks }
  } catch (e) {
    if (e instanceof ApiError) {
      const subject = known.find((f) => f.name === 'subject')
      if (e.errors.subject && subject) e.errors[subject.id] = e.errors.subject
      if (e.errors.topic_id) e.errors.topicId = e.errors.topic_id
    }
    throw e
  }
}

function withFiles(body: Record<string, unknown>, files: File[]) {
  if (!files.length) return body
  const form = new FormData()
  for (const [k, v] of Object.entries(body)) form.append(k, typeof v === 'object' ? JSON.stringify(v) : String(v))
  for (const f of files) form.append('file', f)
  return form
}

const POST: Record<string, (d: Any, files: File[]) => Promise<Any>> = {
  open,
  reply: async (d, files) => {
    const page = await call('POST', `/tickets/${d.id}/entries`, withFiles(d.html !== undefined ? { html: d.html } : { text: d.text }, files))
    return { ...list(t('Message Posted Successfully'))(), ticket: ticketPage(page) }
  },
  ticketedit: (d) => call('PATCH', `/tickets/${d.id}`, { fields: d.fields }),
  login: async (d) => {
    const body = { ...('luser' in d ? { username: d.luser, password: d.lpasswd } : { email: d.lemail, number: d.lticket }), challenge: d.challenge ?? '' }
    const r = await call('POST', '/sessions', body)
    if (r.status === 'link') return { status: 'link', message: t(r.message) }
    return { status: 'ok', redirect: url(r.ticket_id ? `tickets.php?id=${r.ticket_id}` : 'tickets.php'), csrf: '' }
  },
  register: async (d) => {
    const { own, rest } = split(d.fields, ['name', 'email'])
    const r = await call('POST', '/accounts', { name: own.name ?? '', email: own.email ?? '', fields: rest, timezone: d.timezone ?? '', challenge: d.challenge ?? '' })
    return { ok: true, title: r.title, html: r.html }
  },
  profile: async (d) => {
    const { own, rest } = split(d.fields, ['name', 'email'])
    if ((d.passwd1 || d.passwd2) && d.passwd1 !== d.passwd2) throw new ApiError(422, t('Passwords do not match'), { passwd2: t('Passwords do not match') })
    try {
      await call('PATCH', '/me', { name: own.name, fields: rest, timezone: d.timezone, lang: d.lang, ...(d.passwd1 ? { current_password: d.cpasswd, new_password: d.passwd1 } : {}) })
    } catch (e) {
      if (e instanceof ApiError) { if (e.errors.current_password) e.errors.cpasswd = e.errors.current_password; if (e.errors.new_password) e.errors.passwd1 = e.errors.new_password }
      throw e
    }
    return { ok: true }
  },
  emailchange: (d) => call('PUT', '/me/email', d.do === 'confirm' ? { user: Number(d.user), token: d.token } : { email: d.email, password: d.password }),
  pwsend: (d) => call('POST', '/password-resets', { username: d.userid, challenge: d.challenge ?? '' }),
  pwreset: async (d) => {
    const r = await call('PUT', `/password-resets/${encodeURIComponent(d.token)}`, { username: d.userid, new_password: d.password ?? '' })
    return { redirect: url(r.activated ? 'tickets.php' : 'profile.php') }
  },
  statussubscribe: async (d) => {
    const r = await call('POST', '/status/subscriptions', { email: d.email, issue_id: d.issue || 0, services: d.services, challenge: d.challenge ?? '' })
    return { ok: true, message: t(r.message) }
  },
}

export function get<T>(route: string, params: Params): Promise<T> {
  const run = GET[route]
  return run ? (run(params) as Promise<T>) : Promise.reject(new ApiError(404, t('Page Not Found')))
}
export const post = <T,>(route: string, data: unknown, files: File[]): Promise<T> => POST[route]!(data, files) as Promise<T>

/** Django answers, unless the visitor's session is one only the PHP holds (an access link, say) or PHP was asked for. */
export async function usable(phpUser: () => Promise<boolean>): Promise<boolean> {
  if (localStorage.getItem('ost.api') === 'php') return false
  try {
    const d = await call('GET', '/session')
    return !!d.user || !(await phpUser())
  } catch { return false }
}
