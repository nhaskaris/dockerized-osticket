// The Manage screens on /api/v1. The screens are drawn from a description (columns, actions, fields); here it is built
// from the Django resources. Fields keep the names the API uses, except where a screen needs another shape.
import { django } from './django'
import { t } from './i18n'
import { agentZone, pictures } from './tickets'
import * as forms from './manageForms'
import * as queues from './manageQueues'
import * as settings from './manageSettings'
import { when } from './when'

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Any = Record<string, any>
export type Params = Record<string, string | number | undefined>
export type Saved = { ok: true; id?: number; message?: string; warn?: string; secret?: string; until?: string }
type Choice = { id: number | string; name: string }

export const api = async <T = Any>(method: string, path: string, body?: unknown) => (await django<T>(method, path, body)) as T
const updated = () => t('Successfully updated')
const PAGE = 25

// words the API sends as data
const WORDS: Record<string, () => string> = {
  'System Default': () => t('System Default'), 'Top-Level Topic': () => t('Top-Level Topic'), Random: () => t('Random'),
  Unassigned: () => t('Unassigned'), 'Stock Templates': () => t('Stock Templates'), 'Select One': () => t('Select One'),
  Once: () => t('Never'), Daily: () => t('Daily'), Weekly: () => t('Weekly'), Monthly: () => t('Monthly'), Yearly: () => t('Yearly'),
  Monday: () => t('Monday'), Tuesday: () => t('Tuesday'), Wednesday: () => t('Wednesday'), Thursday: () => t('Thursday'),
  Friday: () => t('Friday'), Saturday: () => t('Saturday'), Sunday: () => t('Sunday'),
  'Weekdays (Mon-Fri)': () => t('Weekdays') + ' (' + t('Mon-Fri') + ')', 'Weekends (Sat-Sun)': () => t('Weekends') + ' (' + t('Sat-Sun') + ')',
  First: () => t('First'), Second: () => t('Second'), Third: () => t('Third'), Fourth: () => t('Fourth'), Fifth: () => t('Fifth'), Last: () => t('Last'),
  'Day of the Month Entered': () => t('Day of the Month Entered'), 'Date Entered': () => t('Date Entered'),
  'Business Hours': () => t('Business Hours'), Holidays: () => t('Holidays'),
  January: () => t('January'), February: () => t('February'), March: () => t('March'), April: () => t('April'), May: () => t('May'),
  June: () => t('June'), July: () => t('July'), August: () => t('August'), September: () => t('September'), October: () => t('October'),
  November: () => t('November'), December: () => t('December'),
  Any: () => t('Any'), 'Web Forms': () => t('Web Forms'), 'API Calls': () => t('API Calls'), Emails: () => t('Emails'),
  Equal: () => t('Equal'), 'Not Equal': () => t('Not Equal'), Contains: () => t('Contains'), 'Does Not Contain': () => t('Does Not Contain'),
  'Starts With': () => t('Starts With'), 'Ends With': () => t('Ends With'), 'Matches Regex': () => t('Matches Regex'),
  'Does Not Match Regex': () => t('Does Not Match Regex'), Name: () => t('Name'), Email: () => t('Email'), 'Reply-To Email': () => t('Reply-To Email'),
  'Reply-To Name': () => t('Reply-To Name'), 'Addressee (To and Cc)': () => t('Addressee (To and Cc)'),
  'Reject Ticket': () => t('Reject Ticket'), 'Use Reply-To Email': () => t('Use Reply-To Email'), 'Disable auto-response': () => t('Disable auto-response'),
  'Auto-Response: canned response': () => t('Canned Response'), 'Set Department': () => t('Set Department'), 'Set Priority': () => t('Set Priority'),
  'Set SLA Plan': () => t('Set SLA Plan'), 'Assign Team': () => t('Assign Team'), 'Assign Agent': () => t('Assign Agent'),
  'Set Help Topic': () => t('Set Help Topic'), 'Set Ticket Status': () => t('Set Ticket Status'), 'Send an Email': () => t('Send an Email'),
  'Archive - Move to folder': () => t('Archive') + ' - ' + t('Move to folder'), 'Delete emails': () => t('Delete emails'),
  'Do Nothing (not recommended)': () => t('Do Nothing') + ' (' + t('not recommended') + ')',
  'Ticket End-User Email Templates': () => t('Ticket End-User Email Templates'), 'Ticket Agent Email Templates': () => t('Ticket Agent Email Templates'),
  'Task Email Templates': () => t('Task Email Templates'), 'New Ticket Auto-response': () => t('New Ticket Auto-response'),
  'New Ticket Auto-reply': () => t('New Ticket Auto-reply'), 'New Message Auto-response': () => t('New Message Auto-response'),
  'New Ticket Notice': () => t('New Ticket Notice'), 'Overlimit Notice': () => t('Overlimit Notice'), 'Response/Reply Template': () => t('Response/Reply Template'),
  'New Activity Notice': () => t('New Activity Notice'), 'New Ticket Alert': () => t('New Ticket Alert'), 'New Message Alert': () => t('New Message Alert'),
  'Internal Activity Alert': () => t('Internal Activity Alert'), 'Ticket Assignment Alert': () => t('Ticket Assignment Alert'),
  'Ticket Transfer Alert': () => t('Ticket Transfer Alert'), 'Overdue Ticket Alert': () => t('Overdue Ticket Alert'), 'New Task Alert': () => t('New Task Alert'),
  'New Activity Alert': () => t('New Activity Alert'), 'Task Assignment Alert': () => t('Task Assignment Alert'),
  'Task Transfer Alert': () => t('Task Transfer Alert'), 'Overdue Task Alert': () => t('Overdue Task Alert'),
}
export const word = (s: string) => (WORDS[s] ? WORDS[s]() : s)
export const words = (list: Choice[] | undefined) => (list ?? []).map((c) => ({ id: c.id, name: word(c.name) }))

// ---- field descriptions

export type Field = Any
export const field = (k: string, label: string, type: string, more: Any = {}): Field => ({ k, label, type, ...more })
export const select = (k: string, label: string, options: Choice[] | undefined, more: Any = {}) =>
  field(k, label, 'select', { options: words(options), num: typeof options?.[0]?.id === 'number', ...more })
export const check = (k: string, label: string, text?: string, more: Any = {}) => field(k, label, 'check', { text, ...more })
const statusField = (k = 'is_active') => field(k, t('Status'), 'select', { options: [{ id: 1, name: t('Active') }, { id: 0, name: t('Disabled') }], num: true })

export const badge = (on: boolean, yes = t('Active'), no = t('Disabled')) => ({ badge: on, label: on ? yes : no })
export const dt = (v: unknown) => (typeof v === 'string' && v ? when(v) : '')
export const ids = (v: unknown) => ((v as unknown[]) ?? []).map(Number)
export const strs = (v: unknown) => ((v as unknown[]) ?? []).map(String)
const nameIn = (all: Choice[] | undefined, id: unknown) => word(all?.find((c) => String(c.id) === String(id))?.name ?? '')

export type Spec = {
  path: string
  title: () => string
  add: () => string
  cols: () => [string, string, string?][]
  acts: string[]
  row: (r: Any, o: Any) => Any
  fields: (o: Any, isNew: boolean, d: Any) => Field[]
  tabs?: (isNew: boolean) => [string, string][] | undefined
  /** the API's values as the screen's */
  show?: (v: Any, d: Any) => Any
  /** the screen's values as the API takes them */
  send?: (v: Any, isNew: boolean) => Any | Promise<Any>
  extra?: (d: Any, o: Any) => unknown
  note?: (d: Any) => string
}

const ACTS: Record<string, () => Any> = {
  enable: () => ({ id: 'enable', label: t('Enable') }),
  disable: () => ({ id: 'disable', label: t('Disable'), danger: true }),
  archive: () => ({ id: 'archive', label: t('Archive'), danger: true }),
  delete: () => ({ id: 'delete', label: t('Delete'), danger: true, ask: '1' }),
}

const onOff = (v: Any, ...keys: string[]) => { for (const k of keys) if (k in v) v[k] = !!Number(v[k]) || v[k] === true }
const asNumber = (v: Any, ...keys: string[]) => { for (const k of keys) if (k in v) v[k] = v[k] ? 1 : 0 }
const blankNull = (v: Any, ...keys: string[]) => { for (const k of keys) if (v[k] === '' || v[k] === undefined) v[k] = null }
const dropBlank = (v: Any, ...keys: string[]) => { for (const k of keys) if (v[k] === '' || v[k] === null || v[k] === undefined) delete v[k] }

// ---- help topics

const FIELD_TYPES: Record<string, () => string> = {
  text: () => t('Short Answer'), memo: () => t('Long Answer'), datetime: () => t('Date and Time'), timezone: () => t('Timezone'),
  phone: () => t('Phone Number'), bool: () => t('Checkbox'), choices: () => t('Choices'), files: () => t('File Upload'),
  break: () => t('Section Break'), info: () => t('Information'), priority: () => t('Priority Level'), department: () => t('Department'),
  assignee: () => t('Assignee'),
}
export const fieldType = (id: string, name?: string) => FIELD_TYPES[id]?.() ?? name ?? id
const STATE: Record<string, () => string> = { active: () => t('Active'), disabled: () => t('Disabled'), archived: () => t('Archived') }

const topic: Spec = {
  path: 'help-topics', title: () => t('Help Topics'), add: () => t('Add New Help Topic'), acts: ['enable', 'disable', 'archive', 'delete'],
  cols: () => [['name', t('Help Topic'), 'name'], ['status', t('Status'), 'status'], ['type', t('Type'), 'is_public'], ['priority', t('Priority')], ['dept', t('Department')], ['updated', t('Last Updated'), 'updated'], ['created', t('Date Added'), 'created']],
  row: (r) => ({
    name: r.name + (r.is_default ? ` (${t('Default')})` : ''), status: badge(r.status === 'active', STATE[r.status]?.(), STATE[r.status]?.()),
    type: r.is_public ? t('Public') : t('Private'), priority: r.priority || '—', dept: r.department || '—', updated: dt(r.updated), created: dt(r.created),
  }),
  tabs: () => [['info', t('Help Topic Information')], ['new', t('New ticket options')], ['forms', t('Forms')]],
  fields: (o) => {
    const info = { tab: 'info' }, next = { tab: 'new' }
    const assign = [{ id: '0', name: t('Unassigned') },
      ...(o.agent_id ?? []).filter((c: Choice) => c.id).map((c: Choice) => ({ id: 's' + c.id, name: c.name, group: t('Agents') })),
      ...(o.team_id ?? []).filter((c: Choice) => c.id).map((c: Choice) => ({ id: 't' + c.id, name: c.name, group: t('Teams') }))]
    return [
      check('not_selectable', t('Not selectable for ticket'), t('Not selectable for ticket'), { ...info, help: t('Only used as a parent of other topics') }),
      field('name', t('Topic'), 'text', info),
      field('status', t('Status'), 'select', { ...info, options: Object.entries(STATE).map(([id, name]) => ({ id, name: name() })) }),
      field('is_public', t('Type'), 'select', { ...info, num: true, options: [{ id: 1, name: t('Public') }, { id: 0, name: t('Private/Internal') }] }),
      select('parent_id', t('Parent Topic'), o.parent_id, info),
      field('notes', t('Internal Notes'), 'textarea', info),
      select('department_id', t('Department'), o.department_id, next),
      field('custom_numbers', t('Ticket Number Format'), 'select', { ...next, num: true, options: [{ id: 0, name: t('System Default') }, { id: 1, name: t('Custom') }] }),
      field('number_format', t('Format'), 'text', { ...next, when: ['custom_numbers', 1], help: t('e.g.') + ' ######' }),
      select('sequence_id', t('Sequence'), o.sequence_id, { ...next, when: ['custom_numbers', 1] }),
      select('status_id', t('Status'), o.status_id, next),
      select('priority_id', t('Priority'), o.priority_id, next),
      select('sla_id', t('SLA Plan'), o.sla_id, next),
      select('page_id', t('Thank-You Page'), o.page_id, next),
      field('assign', t('Auto-assign To'), 'select', { ...next, options: assign }),
      check('disable_autoresponse', t('Auto-Response'), t('<strong>Disable</strong> new ticket auto-response'), next),
    ]
  },
  show: (v, d) => {
    asNumber(v, 'is_public', 'custom_numbers')
    v.assign = v.agent_id ? 's' + v.agent_id : v.team_id ? 't' + v.team_id : '0'
    const attached: { id: number; disabled_fields: number[] }[] = v.forms ?? []
    const known: Any[] = d.available_forms ?? []
    v.forms = attached.map((f) => f.id)
    v.fields = attached.flatMap((f) => (known.find((x) => x.id === f.id)?.fields ?? []).map((y: Any) => y.id).filter((id: number) => !f.disabled_fields.includes(id)))
    return v
  },
  send: (v) => {
    onOff(v, 'is_public', 'custom_numbers')
    const assign = String(v.assign ?? '0')
    v.agent_id = assign[0] === 's' ? Number(assign.slice(1)) : 0
    v.team_id = assign[0] === 't' ? Number(assign.slice(1)) : 0
    const on = ids(v.fields)
    const known: Any[] = v._forms ?? []
    v.forms = ids(v.forms).map((id) => ({ id, disabled_fields: (known.find((x) => x.id === id)?.fields ?? []).map((y: Any) => y.id).filter((y: number) => !on.includes(y)) }))
    delete v.assign; delete v.fields; delete v._forms
    return v
  },
  extra: (d) => ({ forms: (d.available_forms ?? []).map((f: Any) => ({ ...f, fields: f.fields.map((x: Any) => ({ ...x, type: fieldType(x.type), visibility: '', name: '' })) })) }),
}

// ---- ticket filters

const actionFields = (a: Any, o: Any): Field[] => {
  if (a.type === 'email') {
    const from = (o.target ?? []).filter((c: Choice) => /^\d+$/.test(String(c.id))).map((c: Choice) => ({ id: Number(c.id), name: c.name }))
    return [field('recipients', t('Recipients'), 'text', { help: '%{user}, name@example.com' }), field('subject', t('Subject'), 'text'),
      field('message', t('Message'), 'textarea'), select('from', t('From Email'), from, { none: t('Select'), num: true })]
  }
  return a.setting ? [select(a.setting.name, word(a.name), a.setting.choices, { none: t('Select One'), num: typeof a.setting.choices[0]?.id === 'number' })] : []
}
const blankSettings = (fields: Field[]) => Object.fromEntries(fields.map((f) => [f.k, f.num ? 0 : '']))

const filter: Spec = {
  path: 'ticket-filters', title: () => t('Ticket Filters'), add: () => t('Add New Filter'), acts: ['enable', 'disable', 'delete'],
  cols: () => [['name', t('Name'), 'name'], ['status', t('Status'), 'is_active'], ['order', t('Order'), 'order'], ['rules', t('Rules')], ['target', t('Target'), 'target'], ['created', t('Created'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r, o) => ({ name: r.name, status: badge(r.is_active), order: r.order, rules: r.rules, target: nameIn(o.target, r.target) || r.target, created: dt(r.created), updated: dt(r.updated) }),
  tabs: () => [['rules', t('Filter Rules')], ['actions', t('Filter Actions')], ['notes', t('Internal Notes')]],
  fields: (o) => [
    field('name', t('Filter Name'), 'text'),
    field('order', t('Execution Order'), 'number', { help: '(1...99)' }),
    check('stop_on_match', '', t('<strong>Stop</strong> processing further on match!')),
    statusField(),
    field('target', t('Target Channel'), 'select', { options: words(o.target), none: t('Select a Channel') }),
    field('match_all', t('Rules Matching Criteria'), 'select', { options: [{ id: 1, name: t('Match All') }, { id: 0, name: t('Match Any') }], num: true, help: t('case-insensitive comparison'), tab: 'rules' }),
    field('notes', t('Internal Notes'), 'rich', { tab: 'notes' }),
  ],
  show: (v, d) => {
    asNumber(v, 'is_active', 'match_all')
    v.order = v.order ?? ''
    const rules = (v.rules as Any[]).map((r) => ({ w: r.field, h: r.how, v: r.value }))
    v.rules = rules.length ? rules : [{ w: '', h: '0', v: '' }]
    v.actions = (v.actions as Any[]).map((a, i) => {
      const type = (d.action_types as Any[]).find((x) => x.type === a.type) ?? { type: a.type, name: a.type }
      const fields = actionFields(type, d.options)
      return { ref: 'I' + i, type: a.type, name: word(type.name), fields, values: { ...blankSettings(fields), ...(Array.isArray(a.settings) ? {} : a.settings) } }
    })
    return v
  },
  send: (v) => {
    onOff(v, 'is_active', 'match_all')
    dropBlank(v, 'order')
    v.rules = (v.rules as Any[]).filter((r) => r.w || r.v).map((r) => ({ field: r.w, how: r.h, value: r.v }))
    v.actions = (v.actions as Any[]).filter((a) => a.ref[0] !== 'D').map((a) => ({ type: a.type, settings: a.values }))
    return v
  },
  extra: (d, o) => ({
    matches: [{ group: t('Fields'), items: words(o.rule_fields) }], matchTypes: words(o.rule_types),
    actionTypes: (d.action_types as Any[]).map((a) => { const fields = actionFields(a, o); return { type: a.type, name: word(a.name), group: t('Actions'), multi: a.multiple, fields, values: blankSettings(fields) } }),
  }),
}

// ---- SLA plans, ban list, API keys, pages, webhooks

const sla: Spec = {
  path: 'sla-plans', title: () => t('Service Level Agreements'), add: () => t('Add New SLA Plan'), acts: ['enable', 'disable', 'delete'],
  cols: () => [['name', t('Name'), 'name'], ['status', t('Status'), 'is_active'], ['period', t('Grace Period (hrs)'), 'grace_period'], ['created', t('Date Added'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ name: r.name + (r.is_default ? ` (${t('Default')})` : ''), status: badge(r.is_active), period: r.grace_period, created: dt(r.created), updated: dt(r.updated) }),
  fields: (o) => [
    field('name', t('Name'), 'text'), statusField(),
    field('grace_period', t('Grace Period (hrs)'), 'number', { help: t('Length of time in hours before a ticket becomes overdue.') }),
    select('schedule_id', t('Schedule'), o.schedule_id),
    check('transient', t('Transient'), undefined, { help: t('SLA can be overridden on ticket transfer or help topic change') }),
    check('disable_overdue_alerts', t('Ticket Overdue Alerts'), t('<strong>Disable</strong> overdue alerts notices')),
    field('notes', t('Internal Notes'), 'textarea'),
  ],
  show: (v) => { asNumber(v, 'is_active'); v.grace_period = v.grace_period ?? ''; return v },
  send: (v) => { onOff(v, 'is_active'); dropBlank(v, 'grace_period'); return v },
}

const ban: Spec = {
  path: 'ban-rules', title: () => t('Banned Email Addresses'), add: () => t('Ban New Email'), acts: ['enable', 'disable', 'delete'],
  cols: () => [['email', t('Email Address'), 'email'], ['status', t('Ban Status'), 'is_active'], ['created', t('Date Added'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ email: r.email, status: badge(r.is_active), created: dt(r.created), updated: dt(r.updated) }),
  fields: () => [field('email', t('Email Address'), 'text'), statusField(), field('notes', t('Internal Notes'), 'textarea')],
  show: (v) => { asNumber(v, 'is_active'); return v },
  send: (v) => { onOff(v, 'is_active'); return v },
}

const SCOPES: Record<string, () => string> = {
  read: () => t('Can read tickets and their attachments'), assign: () => t('Can assign tickets to agents'),
  meta: () => t('Can read help topics, departments, teams and lists'), manage: () => t('Can manage filters and list items'),
}
const apikey: Spec = {
  path: 'api-keys', title: () => t('API Keys'), add: () => t('Add New API Key'), acts: ['enable', 'disable', 'delete'],
  cols: () => [['key', t('API Key'), 'key_prefix'], ['ip', t('IP Address'), 'ip_address'], ['status', t('Status'), 'is_active'], ['used', t('Last used'), 'last_used'], ['expires', t('Expires'), 'expires'], ['created', t('Date Added'), 'created']],
  row: (r) => ({ key: r.key_prefix + '…', ip: r.ip_address, status: r.expired ? badge(false, '', t('Expired')) : badge(r.is_active), used: dt(r.last_used) || t('Never'), expires: dt(r.expires) || '—', created: dt(r.created) }),
  fields: (o, isNew) => {
    const key = { group: t('Key') }, rights = { group: t('Permissions') }, limits = { group: t('Limits') }
    const multi = (k: string, label: string, options: Choice[], help: string) => field(k, label, 'multi', { ...limits, options, help })
    return [
      ...(isNew ? [] : [field('apikey', t('API Key'), 'readonly', { ...key, wide: true, help: t('Only the start of the key is kept; the full key was shown once when it was made') })]),
      field('ip_address', t('IP Address'), 'text', { ...key, readonly: !isNew, help: isNew ? t('The address the requests come from; 0.0.0.0 allows any address') : '' }),
      { ...statusField(), ...key },
      ...(isNew ? [] : [field('usage', t('Use'), 'readonly', { ...key, wide: true })]),
      check('can_create_tickets', '', t('Can Create Tickets <em>(XML/JSON/EMAIL)</em>'), rights),
      check('can_reply_tickets', '', t('Can Reply to Tickets <em>(JSON)</em>'), rights),
      check('can_exec_cron', '', t('Can Execute Cron'), rights),
      field('scopes', t('Permissions'), 'multi', { ...rights, options: Object.entries(SCOPES).map(([id, name]) => ({ id, name: name() })) }),
      field('extra_ips', t('More addresses'), 'textarea', { ...limits, help: t('One address or range (such as 10.0.0.0/24) per line; the key also works from these') }),
      field('expires', t('Expires'), 'date', { ...limits, help: t('Works until the end of this day; leave empty for no end') }),
      multi('topic_ids', t('Only these help topics'), o.topic_ids ?? [], t('Tickets from this key may only use the ticked topics; tick none for any')),
      multi('department_ids', t('Only these departments'), o.department_ids ?? [], t('Tickets from this key may only go to the ticked departments; tick none for any')),
      field('rate_limit', t('Requests per minute'), 'number', { ...limits, help: t('Over this many requests in a minute the key gets "too many requests" until the next minute; leave empty for no limit') }),
      field('notes', t('Internal Notes'), 'textarea', { group: t('Notes') }),
    ]
  },
  show: (v, d) => {
    asNumber(v, 'is_active')
    v.expires = v.expires ?? ''
    v.rate_limit = v.rate_limit ?? ''
    v.topic_ids = strs(v.topic_ids); v.department_ids = strs(v.department_ids)
    const k = d.key
    if (k) {
      v.apikey = k.prefix + '…'
      v.usage = [k.previous_key_until ? t('The previous key still works until %s', dt(k.previous_key_until)) + '.' : '',
        k.last_used ? t('%1$s from %2$s, %3$d requests in all', dt(k.last_used), k.last_ip, k.uses) : t('Never used')].filter(Boolean).join(' ')
    }
    return v
  },
  send: (v, isNew) => {
    onOff(v, 'is_active'); blankNull(v, 'expires', 'rate_limit')
    v.topic_ids = ids(v.topic_ids); v.department_ids = ids(v.department_ids)
    delete v.apikey; delete v.usage
    if (!isNew) delete v.ip_address
    return v
  },
}

const PAGE_TYPES: Record<string, () => string> = { landing: () => t('Landing Page'), offline: () => t('Offline Page'), 'thank-you': () => t('Thank-You Page'), other: () => t('Other') }
const page: Spec = {
  path: 'pages', title: () => t('Site Pages'), add: () => t('Add New Page'), acts: ['enable', 'disable', 'delete'],
  cols: () => [['name', t('Name'), 'name'], ['type', t('Type'), 'type'], ['status', t('Status'), 'is_active'], ['created', t('Date Added'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ name: r.name + (r.in_use ? ` (${t('in-use')})` : ''), type: PAGE_TYPES[r.type]?.() ?? r.type, status: badge(r.is_active), created: dt(r.created), updated: dt(r.updated) }),
  fields: (_o, isNew, d) => [
    field('name', t('Name'), 'text'),
    ...(isNew || PAGE_TYPES[d.values.type] ? [field('type', t('Type'), 'select', { options: Object.entries(PAGE_TYPES).map(([id, name]) => ({ id, name: name() })) }), statusField()] : []),
    field('body', t('Page Body'), 'rich'), field('notes', t('Internal Notes'), 'textarea'),
  ],
  show: (v) => { asNumber(v, 'is_active'); return v },
  send: async (v) => {
    onOff(v, 'is_active')
    if (v.type && !PAGE_TYPES[v.type]) { delete v.type; delete v.is_active }
    const { html, tokens } = await pictures(String(v.body ?? ''))
    return { ...v, body: html, ...(tokens.length ? { new_files: tokens } : {}) }
  },
}

const EVENTS: Record<string, () => string> = {
  new_ticket: () => t('New Ticket'), ticket_closed: () => t('Ticket Closed'), staff_reply: () => t('Staff Reply'),
  client_reply: () => t('Client Reply'), staff_note: () => t('Internal Note by Staff'),
}
const eventName = (e: string) => EVENTS[e.replace(/^(ticket\.|event_)/, '').replace(/\./g, '_')]?.() ?? e
const webhook: Spec = {
  path: 'webhooks', title: () => t('Webhooks'), add: () => t('Add New Webhook'), acts: ['enable', 'disable', 'delete'],
  cols: () => [['name', t('Name'), 'name'], ['url', t('URL'), 'url'], ['events', t('Active Events')], ['topics', t('Help Topics')], ['status', t('Status'), 'is_active']],
  row: (r, o) => ({
    name: r.name, url: r.url.length > 50 ? r.url.slice(0, 50) + '...' : r.url, events: (r.events as string[]).map(eventName).join(', '),
    topics: (r.topic_ids as number[]).map((i) => nameIn(o.topic_ids, i) || '#' + i).join(', ') || t('All'), status: badge(r.is_active),
  }),
  fields: (o) => [
    field('name', t('Name'), 'text'), check('is_active', t('Status'), t('Active')),
    field('url', t('Payload URL'), 'text', { help: 'https://slack.com/api/webhooks/...' }),
    field('headers', t('Custom Headers'), 'textarea', { help: t('One per line') }),
    field('timeout', t('Timeout'), 'number', { help: t('seconds') }),
    field('max_retries', t('Retries'), 'number', { help: t('Failed deliveries are retried by cron with increasing delays (1m, 5m, 15m, 1h, 6h). 0 disables retries.') }),
    field('topic_ids', t('Only for'), 'multi', { options: o.topic_ids ?? [], help: t('Leave all unchecked to send events for all help topics.') }),
    field('events', t('Trigger Events'), 'multi', { options: (o.events ?? []).map((c: Choice) => ({ id: c.id, name: eventName(String(c.id)) })) }),
  ],
  show: (v) => { v.topic_ids = strs(v.topic_ids); return v },
  send: (v) => { v.topic_ids = ids(v.topic_ids); dropBlank(v, 'timeout', 'max_retries'); return v },
}

// ---- schedules and template sets

const schedule: Spec = {
  path: 'schedules', title: () => t('Schedules'), add: () => t('Add New Schedule'), acts: ['delete'],
  cols: () => [['name', t('Name'), 'name'], ['type', t('Type'), 'type'], ['created', t('Created'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ name: `${r.name} (${r.entries})`, type: word(r.type), created: dt(r.created), updated: dt(r.updated) }),
  fields: (o, isNew) => [
    field('name', t('Name'), 'text'),
    isNew ? select('type', t('Type'), o.type) : field('type_name', t('Type'), 'readonly'),
    field('timezone', t('Timezone'), 'select', { options: (o.timezone ?? []).map((z: Choice) => ({ id: z.id, name: String(z.name).replaceAll('/', ' / ') })), none: t("Schedule's timezone"), zero: '', help: t('Leave selection empty for Floating Timezone') }),
    field('description', t('Description'), 'textarea'),
  ],
  show: (v, d) => { v.type_name = nameIn(d.options.type, v.type); return v },
  send: (v, isNew) => { delete v.type_name; if (!isNew) delete v.type; return v },
}

const tplset: Spec = {
  path: 'template-sets', title: () => t('Email Template Sets'), add: () => t('Add New Template Set'), acts: ['enable', 'disable', 'delete'],
  cols: () => [['name', t('Name'), 'name'], ['status', t('Status'), 'is_active'], ['inuse', t('In-Use'), 'in_use'], ['created', t('Date Added'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ name: r.name + (r.is_default ? ` (${t('System Default')})` : ''), status: badge(r.is_active), inuse: r.in_use ? t('Yes') : t('No'), created: dt(r.created), updated: dt(r.updated) }),
  fields: (o, isNew) => [
    field('name', t('Name'), 'text'), statusField(),
    ...(isNew ? [select('clone_from', t('Template Set To Clone'), o.clone_from), select('language', t('Language'), o.language, { when: ['clone_from', 0] })]
      : [field('language_name', t('Language'), 'readonly')]),
    field('notes', t('Internal Notes'), 'rich'),
  ],
  show: (v, d) => { asNumber(v, 'is_active'); v.language_name = nameIn(d.options.language, v.language); v.clone_from = 0; return v },
  send: (v, isNew) => { onOff(v, 'is_active'); delete v.language_name; if (!isNew) { delete v.language; delete v.clone_from } return v },
  extra: (d) => ({ templates: (d.templates ?? []).map((x: Any) => ({ group: word(x.group), code: x.code, name: word(x.name), desc: '', updated: dt(x.updated) })) }),
}

// ---- e-mail addresses

const MAILBOX: [string, string][] = [['active', 'mailbox_active'], ['host', 'mailbox_host'], ['port', 'mailbox_port'], ['folder', 'mailbox_folder'],
  ['protocol', 'mailbox_protocol'], ['auth', 'mailbox_auth_bk'], ['fetch_frequency', 'mailbox_fetchfreq'], ['fetch_max', 'mailbox_fetchmax'],
  ['after_fetch', 'mailbox_postfetch'], ['archive_folder', 'mailbox_archivefolder']]
const SMTP: [string, string][] = [['active', 'smtp_active'], ['host', 'smtp_host'], ['port', 'smtp_port'], ['auth', 'smtp_auth_bk'], ['allow_spoofing', 'smtp_allow_spoofing']]

const email: Spec = {
  path: 'emails', title: () => t('Email Addresses'), add: () => t('Add New Email'), acts: ['delete'],
  cols: () => [['email', t('Email'), 'email'], ['priority', t('Priority'), 'priority_id'], ['dept', t('Department'), 'department_id'], ['created', t('Created'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r, o) => ({
    email: (r.name ? `${r.name} <${r.email}>` : r.email) + (r.is_default ? ` (${t('Default')})` : ''),
    priority: nameIn(o.priority_id, r.priority_id), dept: nameIn(o.department_id, r.department_id), created: dt(r.created), updated: dt(r.updated),
  }),
  tabs: (isNew) => (isNew ? undefined : [['account', t('Account')], ['mailbox', t('Remote Mailbox')], ['smtp', `${t('Outgoing')} (SMTP)`]]),
  fields: (o, isNew) => {
    const account = { tab: 'account' }, box = { tab: 'mailbox' }, out = { tab: 'smtp' }
    const onoff = [{ id: 1, name: t('Enable') }, { id: 0, name: t('Disable') }]
    const basic = { id: 'basic', name: t('Username and password') }
    const fields = [
      field('email', t('Email Address'), 'text', { ...account, help: t('Changing Email Address will invalidates set Credentials') }),
      field('name', t('Email Name'), 'text', account),
      field('info1', t('New Ticket Settings'), 'info', account),
      select('department_id', t('Department'), o.department_id, account),
      select('priority_id', t('Priority'), o.priority_id, account),
      select('topic_id', t('Help Topic'), o.topic_id, account),
      check('disable_autoresponse', t('Auto-Response'), t('<strong>Disable</strong> for %s', t('this email')), account),
      field('notes', t('Internal Notes'), 'rich', account),
    ]
    return isNew ? fields : [...fields,
      field('mailbox_host', t('Hostname'), 'text', box), field('mailbox_port', t('Port Number'), 'number', box),
      field('mailbox_folder', t('Mail Folder'), 'text', { ...box, help: 'INBOX' }),
      field('mailbox_protocol', t('Protocol'), 'select', { ...box, options: o['mailbox.protocol'], none: t('Select protocol') }),
      field('mailbox_auth_bk', t('Authentication'), 'auth', { ...box, options: [basic], none: t('Select Type'), account: 'mailbox' }),
      field('info2', t('Email Fetching'), 'info', box),
      field('mailbox_active', t('Status'), 'select', { ...box, options: onoff, num: true }),
      field('mailbox_fetchfreq', t('Fetch Frequency'), 'number', { ...box, help: t('minutes') }),
      field('mailbox_fetchmax', t('Emails Per Fetch'), 'number', box),
      field('mailbox_postfetch', t('Fetched Emails'), 'select', { ...box, options: words(o['mailbox.after_fetch']), none: t('Select Action') }),
      field('mailbox_archivefolder', t('Archive'), 'text', { ...box, when: ['mailbox_postfetch', 'archive'] }),
      field('smtp_active', t('Status'), 'select', { ...out, options: onoff, num: true }),
      field('smtp_host', t('Hostname'), 'text', out), field('smtp_port', t('Port Number'), 'number', out),
      field('smtp_auth_bk', t('Authentication'), 'auth', { ...out, options: [{ id: 'mailbox', name: t('Same as Remote Mailbox') }, basic, { id: 'none', name: t('None - No Authentication Required') }], none: t('Select Type'), account: 'smtp' }),
      check('smtp_allow_spoofing', t('Header Spoofing'), t('Allow for this Email'), out),
    ]
  },
  show: (v) => {
    for (const [from, to] of MAILBOX) if (v.mailbox) v[to] = v.mailbox[from]
    for (const [from, to] of SMTP) if (v.smtp) v[to] = v.smtp[from]
    asNumber(v, 'mailbox_active', 'smtp_active')
    for (const k of ['mailbox_port', 'mailbox_fetchfreq', 'mailbox_fetchmax', 'smtp_port']) if (k in v) v[k] = v[k] || ''
    delete v.mailbox; delete v.smtp
    return v
  },
  send: (v, isNew) => {
    const take = (map: [string, string][]) => Object.fromEntries(map.map(([from, to]) => [from, v[to]]))
    if (!isNew) {
      onOff(v, 'mailbox_active', 'smtp_active')
      for (const k of ['mailbox_port', 'mailbox_fetchfreq', 'mailbox_fetchmax', 'smtp_port']) v[k] = Number(v[k]) || 0
      v.mailbox = take(MAILBOX); v.smtp = take(SMTP)
    }
    for (const k of Object.keys(v)) if (/^(mailbox|smtp)_/.test(k) || k.startsWith('_')) delete v[k]
    return v
  },
}

const sequence: Spec = {
  path: 'sequences', title: () => t('Number Sequences'), add: () => t('Add New Sequence'), acts: ['delete'],
  cols: () => [['name', t('Name'), 'name'], ['next', t('Next Number'), 'next'], ['increment', t('Increment'), 'increment'], ['padding', t('Padding Character'), 'padding'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ name: r.name + (r.in_use ? ` (${t('in-use')})` : ''), next: r.next, increment: r.increment, padding: r.padding, updated: dt(r.updated) }),
  fields: () => [
    field('name', t('Name'), 'text'),
    field('next', t('Next Number'), 'number', { help: t('The number the next ticket or task gets') }),
    field('increment', t('Increment'), 'number', { help: t('How much the number grows each time') }),
    field('padding', t('Padding Character'), 'text', { help: t('Fills the number up to the length of the format, for example 0') }),
    field('info', t('The look of a number, such as HUA-#####, is the number format under Settings > Tickets or Tasks, or on a help topic.'), 'info'),
  ],
  send: (v) => { delete v.info; dropBlank(v, 'next', 'increment'); return v },
}

const specs = (): Record<string, Spec> => ({ sequence, topic, filter, sla, schedule, email, ban, page, apikey, tplset, webhook, form: forms.form, list: forms.list })

// ---- the screens' routes

async function list(spec: Spec, p: Params) {
  const [rows, form] = await Promise.all([api<{ results: Any[] }>('GET', `/${spec.path}`), api('GET', `/${spec.path}/form`), agentZone()])
  const cols = spec.cols()
  const sorted = rows.results.slice()
  const by = cols.find((c) => c[2] && c[0] === p.sort)?.[2] ?? (p.sort as string | undefined)
  if (by) sorted.sort((a, b) => String(a[by] ?? '').localeCompare(String(b[by] ?? ''), undefined, { numeric: true }) * (p.order === 'DESC' ? -1 : 1))
  const pages = Math.max(1, Math.ceil(sorted.length / PAGE))
  const at = Math.min(pages, Number(p.p) || 1)
  return {
    rows: sorted.slice((at - 1) * PAGE, at * PAGE).map((r) => ({ id: r.id, ...spec.row(r, form.options ?? {}) })),
    total: sorted.length, page: at, pages, sort: p.sort, order: p.order, csrf: '', available: [],
    title: spec.title(), add: spec.add(), cols: cols.map(([k, label, sort]) => ({ k, label, sort: sort ? k : '' })),
    acts: spec.acts.map((a) => ({ danger: false, ask: '', ...ACTS[a]!() })),
  }
}

async function item(spec: Spec, p: Params) {
  const id = Number(p.id) || 0
  const [d] = await Promise.all([api('GET', id ? `/${spec.path}/${id}` : `/${spec.path}/form`), agentZone()])
  const options = d.options ?? {}
  let values: Any = { ...d.values }
  if (!id && p.clone && spec === schedule) {
    const source = (await api('GET', `/schedules/${p.clone}`)).values
    values = { ...values, type: source.type, timezone: source.timezone, description: `Copy of ${source.name}`, clone_from: Number(p.clone) }
  }
  const shown = spec.show ? spec.show(values, d) : values
  const extra: Any | undefined = spec.extra ? (spec.extra(d, options) as Any) : undefined
  if (spec === topic) shown._forms = d.available_forms ?? []
  if (spec === schedule && id) {
    const [own, all] = await Promise.all([Promise.resolve(d.entries ?? []), api<{ results: Any[] }>('GET', '/schedules')])
    return {
      isNew: false, title: spec.title(), fields: spec.fields(options, false, d), values: shown, csrf: '',
      extra: {
        entries: own.map((e: Any) => ({ id: e.id, name: e.name, desc: e.when, updated: dt(e.updated) })), bizhrs: d.values.type === 'bizhrs',
        holidays: (options.holidays ?? []).map((h: Choice) => ({ id: h.id, name: h.name, n: all.results.find((r) => r.id === h.id)?.entries ?? 0 })),
        tz: d.values.timezone ?? '',
      },
    }
  }
  return { isNew: !id, title: id ? spec.title() : spec.add(), tabs: spec.tabs?.(!id), fields: spec.fields(options, !id, d), values: shown, extra, csrf: '' }
}

async function save(spec: Spec, body: Any): Promise<Saved> {
  if (spec === forms.form || spec === forms.list) return forms.saveEditor(spec.path, body, spec === forms.list)
  const { id, ...rest } = body
  const values = spec.send ? await spec.send({ ...rest }, !id) : rest
  const d = await api(id ? 'PATCH' : 'POST', id ? `/${spec.path}/${id}` : `/${spec.path}`, values)
  return { ok: true, id: d.values?.id, secret: d.secret, message: id ? updated() : t('Successfully added') }
}

export async function bulk(path: string, body: Any): Promise<Saved> {
  const d = await api<{ done: number[]; failed: { detail: string }[] }>('POST', path, body)
  if (!d.done.length && d.failed.length) throw new Error(d.failed[0]?.detail)
  return { ok: true, message: updated(), warn: d.failed[0]?.detail }
}

// ---- schedule entries, message templates, sign-in of a mail account

const time = (v: unknown) => String(v ?? '').slice(0, 5)

async function entry(p: Params) {
  const d = await api('GET', p.xid ? `/schedules/${p.id}/entries/${p.xid}` : `/schedules/${p.id}/entries/form`)
  const o = d.options
  const days = words(o.monthly_day)
  const v: Any = { ...d.values, starts_at: time(d.values.starts_at), ends_at: time(d.values.ends_at), stops_on: d.values.stops_on ?? '' }
  for (const k of ['monthly_day', 'yearly_day', 'yearly_month']) v[k] = v[k] ? String(v[k]) : ''
  const hours = ['all_day', false]
  return {
    isNew: !p.xid, title: p.xid ? v.name : t('Add New Entry'), csrf: '', values: v,
    note: t('All times are in %s timezone', d.timezone || t('Floating')),
    fields: [
      field('name', t('Name'), 'text'), field('starts_on', t('Starts on'), 'date'), check('all_day', t('All Day'), t('Full 24-hour day')),
      field('starts_at', t('Starts at'), 'time', { when: hours }), field('ends_at', t('Ends at'), 'time', { when: hours }),
      field('repeats', t('Repeats'), 'select', { options: words(o.repeats) }),
      field('stops_on', t('Until'), 'date', { help: t('Forever'), when: ['repeats', ['daily', 'weekly', 'monthly', 'yearly']] }),
      field('weekly_day', t('Day of the Week'), 'select', { options: words(o.weekly_day), none: t('Select Day of the Week'), when: ['repeats', 'weekly'] }),
      field('monthly', t('On the'), 'select', { options: words(o.monthly), when: ['repeats', 'monthly'] }),
      field('monthly_day', t('Day'), 'select', { options: days, none: t('Day'), when: [['repeats', 'monthly'], ['monthly', 'day', true]] }),
      field('yearly', t('On the'), 'select', { options: words(o.yearly), when: ['repeats', 'yearly'] }),
      field('yearly_day', t('Day'), 'select', { options: days, none: t('Day'), when: [['repeats', 'yearly'], ['yearly', 'date', true]] }),
      field('yearly_month', t('In'), 'select', { options: words(o.yearly_month), none: t('Month'), when: [['repeats', 'yearly'], ['yearly', 'date', true]] }),
    ],
  }
}

async function saveEntry(body: Any): Promise<Saved> {
  const { id, xid, res: _res, code: _code, ...v } = body
  blankNull(v, 'stops_on', 'monthly_day', 'yearly_day', 'yearly_month')
  dropBlank(v, 'starts_on', 'starts_at', 'ends_at')
  await api(xid ? 'PATCH' : 'POST', xid ? `/schedules/${id}/entries/${xid}` : `/schedules/${id}/entries`, v)
  return { ok: true, message: xid ? updated() : t('Successfully added') }
}

async function diagnostic(p: Params) {
  const d = await api<{ timeline: (string | Any)[] }>('GET', `/schedules/${p.id}/diagnostic?date=${encodeURIComponent(String(p.date))}&hours=${p.hours}`)
  return { timeline: d.timeline.map((l) => (typeof l === 'string' ? l : `${l.date}  ${time(l.from)} - ${time(l.to)}  (${l.hours} h)`)) }
}

async function template(p: Params) {
  const d = await api('GET', `/template-sets/${p.id}/templates/${p.code}`)
  return {
    isNew: false, title: word(d.name), csrf: '', values: d.values, note: d.set.name,
    fields: [field('subject', t('Subject'), 'text', { wide: true }), field('body', t('Message Body'), 'rich')],
  }
}

async function authDialog(body: Any) {
  const d = await api('POST', `/emails/${body.id}/authentication/preview`, { type: body.type })
  return {
    title: t('Authentication'), notice: d.has_password ? t('Leave the password empty to keep it.') : '', csrf: '',
    fields: body.auth === 'basic' ? [field('username', t('Username'), 'text'), field('passwd', t('Password'), 'password')] : [],
    values: { username: d.username, passwd: '', _keep_passwd: d.has_password },
  }
}

async function saveAuth(body: Any): Promise<Saved> {
  const prefix = body.type === 'smtp' ? 'smtp_' : 'mailbox_'
  const form = body.form ?? {}
  await api('PUT', `/emails/${body.id}/authentication`, {
    type: body.type, auth: body.auth, username: body.values?.username ?? '', password: body.values?.passwd ?? '',
    ...(form[prefix + 'host'] ? { host: form[prefix + 'host'] } : {}), ...(Number(form[prefix + 'port']) ? { port: Number(form[prefix + 'port']) } : {}),
    ...(body.type === 'mailbox' && form.mailbox_protocol ? { protocol: form.mailbox_protocol } : {}),
  })
  return { ok: true, message: updated() }
}

async function mailTest(): Promise<Any> {
  const [emails] = await Promise.all([api<{ results: Any[] }>('GET', '/emails')])
  return {
    isNew: false, title: t('Test Outgoing Email'), csrf: '', values: { email_id: 0, email: '' },
    fields: [
      field('info', t('Use the following form to test whether your Outgoing Email settings are properly established.'), 'info'),
      field('email_id', t('From'), 'select', { options: emails.results.map((e) => ({ id: e.id, name: e.name ? `${e.name} <${e.email}>` : e.email })), none: t('Select FROM Email'), num: true }),
      field('email', t('To'), 'text'),
    ],
  }
}

export async function read(route: string, p: Params): Promise<unknown> {
  const spec = specs()[String(p.res)]
  if (route === 'managequeueitem') return queues.queueItem(p)
  if (route === 'managequeuecolumn') return queues.column(Number(p.id) || 0)
  if (route === 'managequeuesort') return queues.sorting(Number(p.id) || 0)
  if (route === 'manageitem' && String(p.res).startsWith('set')) return settings.settings(String(p.res))
  if (route === 'managelist') return spec && list(spec, p)
  if (route === 'manageitem') return p.res === 'emailtest' ? mailTest() : spec && item(spec, p)
  if (route === 'managescheduleentry') return entry(p)
  if (route === 'managediagnostic') return diagnostic(p)
  if (route === 'managetemplate') return template(p)
  if (route === 'managefieldconfig') return forms.fieldConfig(p)
  if (route === 'managelistitems') return forms.listItems(p)
  if (route === 'managelistitem') return forms.listItem(p)
  return undefined
}

export async function write(route: string, body: Any): Promise<Saved | Any | undefined> {
  const [name, res = ''] = route.split('&res=')
  const spec = specs()[res]
  if (name === 'managequeuesave') return queues.saveQueue(body)
  if (name === 'managequeuepreview') return queues.previewQueue(body)
  if (name === 'managequeuesavecolumn') return queues.saveColumn(body)
  if (name === 'managequeuesavesort') return queues.saveSorting(body)
  if (name === 'managesave' && res === 'emailtest') {
    await api('POST', `/emails/${body.email_id || 0}/test`, { to: body.email })
    return { ok: true, message: t('Message sent') }
  }
  if (name === 'managesave' && res.startsWith('set')) return settings.saveSettings(res, body)
  if (name === 'managemass' && res === 'queue') return settings.queueMass(body)
  if (name === 'managelogodelete') return settings.deleteLogo(body)
  if (name === 'managesave') return spec && save(spec, body)
  if (name === 'managemass') return spec && bulk(`/${spec.path}/bulk`, body)
  if (name === 'manageapikeyrotate') {
    const d = await api('POST', `/api-keys/${body.id}/rotate`, { grace: body.grace })
    await agentZone()
    return { ok: true, secret: d.secret, until: dt(d.previous_key_until) }
  }
  if (name === 'managesavefieldconfig') return forms.saveFieldConfig(body)
  if (name === 'managesavelistitem') return forms.saveListItem(body)
  if (name === 'managelistitemsmass') return forms.listItemsMass(body)
  if (name === 'managesaveentry') return saveEntry(body)
  if (name === 'managescheduleentries') return bulk(`/schedules/${body.id}/entries/bulk`, { action: 'delete', ids: body.ids })
  if (name === 'managesavetemplate') {
    await api('PUT', `/template-sets/${body.id}/templates/${body.code}`, { subject: body.subject, body: body.body })
    return { ok: true, message: updated() }
  }
  if (name === 'manageemailauth') return authDialog(body)
  if (name === 'managesaveemailauth') return saveAuth(body)
  return undefined
}

export async function writeForm(route: string, body: Any, files: File[]): Promise<Any | undefined> {
  if (route === 'managelistimport') return forms.importItems(body, files)
  if (route === 'managelogoupload') return settings.uploadLogo(body, files)
  return undefined
}

/** The API's error names as the screen's fields are called. */
export function errorName(res: string, name: string) {
  if (res === 'email') return name === 'mailbox.auth' ? 'mailbox_auth_bk' : name === 'smtp.auth' ? 'smtp_auth_bk' : name.replace('.', '_').replace('_fetch_frequency', '_fetchfreq').replace('_fetch_max', '_fetchmax').replace('_after_fetch', '_postfetch').replace('_archive_folder', '_archivefolder')
  return res === 'topic' && (name === 'agent_id' || name === 'team_id') ? 'assign' : name
}
