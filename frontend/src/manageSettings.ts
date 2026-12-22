// The settings tabs (and the company profile with its logos) on /api/v1/settings.
import { t } from './i18n'
import { agentZone } from './tickets'
import { type Any, api, bulk, check, dt, field, type Field, type Saved, word } from './manageData'

type Choice = { id: number | string; name: string }
const info = (k: string, label: string, more: Any = {}) => field(k, label, 'info', more)
const pairs = (list: [string, string][]) => list.map(([id, name]) => ({ id, name }))
const enable = (label: string, more: Any = {}, text = t('Enable')) => (k: string) => check(k, label, text, more)
const pick = (k: string, label: string, options: Choice[] | undefined, more: Any = {}) => field(k, label, 'select', { options: (options ?? []).map((c) => ({ id: c.id, name: word(c.name) })), ...more })
const num = (k: string, label: string, help = '', more: Any = {}) => field(k, label, 'number', { help, ...more })
const text = (k: string, label: string, more: Any = {}) => field(k, label, 'text', more)

const names = () => pairs([['first', t('First')], ['last', t('Last')], ['full', t('First Last')], ['legal', t('First M. Last')], ['lastfirst', t('Last, First')], ['formal', t('Mr. Last')], ['short', t('First L.')], ['shortformal', t('F. Last')], ['complete', t('Mr. First M. Last Sr.')], ['original', t('-- As Entered --')]])
const enableDisable = () => [{ id: 1, name: t('Enable') }, { id: 0, name: t('Disable') }]

// one alert: its switch, then who receives it
const alert = (name: string, label: string, who: [string, string][], more: Any = {}) => [
  field(name + '_active', label, 'select', { options: enableDisable(), num: true, ...more }),
  ...who.map(([k, l]) => check(`${name}_${k}`, '', l, more)),
]

type Group = { title: () => string; tabs?: () => [string, string][]; fields: (o: Any, d: Any) => Field[] }

const GROUPS: Record<string, Group> = {
  emails: {
    title: () => t('Email Settings and Options'),
    fields: (o) => [
      info('i0', t('Note that some of the global settings can be overridden at department/email level.')),
      pick('default_template_id', t('Default Template Set'), o.default_template_id, { none: t('Select Default Email Template Set'), zero: '' }),
      pick('default_email_id', t('Default System Email'), o.default_email_id, { none: t('Select One'), zero: '' }),
      pick('alert_email_id', t('Default Alert Email'), (o.alert_email_id ?? []).filter((c: Choice) => c.id !== '0'), { none: t('Use Default System Email (above)'), zero: '0' }),
      text('admin_email', t("Admin's Email Address")),
      enable(t('Verify Email Addresses'), {}, t('Verify email address domain'))('verify_email_addrs'),
      info('i1', t('Incoming Emails')),
      enable(t('Email Fetching'))('enable_mail_polling'),
      enable('', {}, t('Fetch on auto-cron'))('enable_auto_cron'),
      enable(t('Strip Quoted Reply'))('strip_quoted_reply'),
      text('reply_separator', t('Reply Separator Tag')),
      enable(t('Emailed Tickets Priority'))('use_email_priority'),
      enable(t('Accept All Emails'), {}, t('Accept email from unknown Users'))('accept_unregistered_email'),
      enable(t('Accept Email Collaborators'), {}, t('Automatically add collaborators from email fields'))('add_email_collabs'),
      info('i2', t('Outgoing Emails')),
      pick('default_smtp_id', t('Default MTA'), (o.default_smtp_id ?? []).map((c: Choice) => (c.id === '0' ? { id: '0', name: t('None: Use PHP mail function') } : c))),
      enable(t('Attachments'), {}, t('Email attachments to the user'))('email_attachments'),
    ],
  },
  kb: {
    title: () => t('Knowledge Base Settings and Options'),
    fields: () => [
      info('i0', t("Disabling knowledge base disables clients' interface.")),
      enable(t('Knowledge Base Status'), {}, t('Enable Knowledge Base'))('enable_kb'),
      enable('', {}, t('Require Client Login'))('restrict_kb'),
      enable(t('Canned Responses'), {}, t('Enable Canned Responses'))('enable_premade'),
    ],
  },
  users: {
    title: () => t('User Settings and Options'),
    tabs: () => [['settings', t('Settings')], ['templates', t('Templates')]],
    fields: (o) => {
      const s = { tab: 'settings' }
      return [
        info('i0', t('General Settings'), s),
        pick('client_name_format', t('Name Formatting'), names(), s), pick('client_avatar', t('Avatar Source'), o.client_avatar, s),
        info('i1', t('Authentication Settings'), s),
        check('clients_only', t('Registration Required'), t('Require registration and login to create tickets'), s),
        pick('client_registration', t('Registration Method'), pairs([['disabled', t('Disabled — All users are guests')], ['public', t('Public — Anyone can register')], ['closed', t('Private — Only agents can register users')]]), s),
        pick('client_passwd_policy', t('Password Policy'), o.client_passwd_policy, s),
        pick('client_max_logins', t('User Excessive Logins'), o.client_max_logins, { ...s, help: t('failed login attempt(s) allowed before a lock-out is enforced') }),
        pick('client_login_timeout', '', o.client_login_timeout, { ...s, help: t('minutes locked out') }),
        num('client_session_timeout', t('User Session Timeout'), t('minutes'), s),
        num('client_session_max_lifetime', t('User Session Lifetime'), t('minutes') + ' ' + t('(0 to disable)'), s),
        check('allow_auth_tokens', t('Authentication Token'), t('Enable use of authentication tokens to auto-login users'), s),
        check('client_verify_email', t('Client Quick Access'), t('Require email verification on "Check Ticket Status" page'), s),
      ]
    },
  },
  agents: {
    title: () => t('Agent Settings and Options'),
    tabs: () => [['settings', t('Settings')], ['templates', t('Templates')]],
    fields: (o) => {
      const s = { tab: 'settings' }
      return [
        info('i0', t('General Settings'), s),
        pick('agent_name_format', t('Name Formatting'), names(), s),
        check('hide_staff_name', t('Agent Identity Masking'), t("Hide agent's name on responses."), s),
        pick('agent_avatar', t('Avatar Source'), o.agent_avatar, s),
        enable(t('Disable Agent Collaborators'), s)('disable_agent_collabs'),
        info('i1', t('Authentication Settings'), s),
        pick('agent_passwd_policy', t('Password Policy'), o.agent_passwd_policy, s),
        enable(t('Allow Password Resets'), s)('allow_pw_reset'),
        num('pw_reset_window', t('Reset Token Expiration'), t('minutes'), s),
        check('require_agent_2fa', t('Multifactor Authentication'), t('Require agents to turn on 2FA'), s),
        pick('staff_max_logins', t('Agent Excessive Logins'), o.staff_max_logins, { ...s, help: t('failed login attempt(s) allowed before a lock-out is enforced') }),
        pick('staff_login_timeout', '', o.staff_login_timeout, { ...s, help: t('minutes locked out') }),
        num('staff_session_timeout', t('Agent Session Timeout'), t('minutes'), s),
        num('staff_session_max_lifetime', t('Agent Session Lifetime'), t('minutes'), s),
        enable(t('Bind Agent Session to IP'), s)('staff_ip_binding'),
      ]
    },
  },
  tasks: {
    title: () => t('Task Settings and Options'),
    tabs: () => [['settings', t('Settings')], ['alerts', t('Alerts & Notices')]],
    fields: (o) => {
      const s = { tab: 'settings' }, a = { tab: 'alerts' }
      const adm = t('Admin Email'), mgr = t('Department Manager'), mem = t('Department Members'), asg = t('Assigned Agent / Team')
      return [
        info('i0', t('Global default task settings and options.'), s),
        text('task_number_format', t('Default Task Number Format'), s),
        pick('task_sequence_id', t('Default Task Number Sequence'), o.task_sequence_id, s),
        pick('default_task_priority_id', t('Default Priority'), o.default_task_priority_id, s),
        info('i1', t('Attachments'), s),
        ...alert('task_alert', t('New Task Alert'), [['admin', adm], ['dept_manager', mgr], ['dept_members', mem]], a),
        ...alert('task_activity_alert', t('New Activity Alert'), [['laststaff', t('Last Respondent')], ['assigned', asg], ['dept_manager', mgr]], a),
        ...alert('task_assignment_alert', t('Task Assignment Alert'), [['staff', asg], ['team_lead', t('Team Lead')], ['team_members', t('Team Members')]], a),
        ...alert('task_transfer_alert', t('Task Transfer Alert'), [['assigned', asg], ['dept_manager', mgr], ['dept_members', mem]], a),
        ...alert('task_overdue_alert', t('Overdue Task Alert'), [['assigned', asg], ['dept_manager', mgr], ['dept_members', mem]], a),
      ]
    },
  },
  tickets: {
    title: () => t('Ticket Settings and Options'),
    tabs: () => [['settings', t('Settings')], ['autoresp', t('Autoresponder')], ['alerts', t('Alerts and Notices')], ['queues', t('Queues')]],
    fields: (o) => {
      const s = { tab: 'settings' }, r = { tab: 'autoresp' }, a = { tab: 'alerts' }
      const adm = t('Admin Email'), mgr = t('Department Manager'), mem = t('Department Members'), asg = t('Assigned Agent / Team'), last = t('Last Respondent'), acct = t('Organization Account Manager')
      const on = (k: string, label: string) => enable(label, s)(k)
      return [
        info('i0', t('System-wide default ticket settings and options.'), s),
        text('ticket_number_format', t('Default Ticket Number Format'), s),
        pick('ticket_sequence_id', t('Default Ticket Number Sequence'), o.ticket_sequence_id, s),
        on('queue_bucket_counts', t('Top-Level Ticket Counts')),
        pick('default_ticket_status_id', t('Default Status'), o.default_ticket_status_id, s),
        pick('default_priority_id', t('Default Priority'), o.default_priority_id, s),
        pick('default_sla_id', t('Default SLA'), o.default_sla_id, s),
        pick('default_help_topic', t('Default Help Topic'), o.default_help_topic, s),
        pick('ticket_lock', t('Lock Semantics'), pairs([['0', t('Disabled')], ['1', t('Lock on view')], ['2', t('Lock on activity')]]), s),
        pick('default_ticket_queue', t('Default Ticket Queue'), o.default_ticket_queue, s),
        num('max_open_tickets', t('Maximum Open Tickets'), t('per end user'), s),
        num('min_staff_reply_chars', t('Minimum Staff Reply Length'), t('characters (0 disables minimum length check)'), s),
        check('enable_captcha', t('Human Verification'), t('Enable CAPTCHA on new web tickets.'), s),
        on('collaborator_ticket_visibility', t('Collaborator Tickets Visibility')), on('auto_claim_tickets', t('Claim on Response')),
        on('auto_refer_closed', t('Auto-refer on Close')), on('require_topic_to_close', t('Require Help Topic to Close')), on('allow_external_images', t('Allow External Images')),
        info('i1', t('Attachments'), { ...s, text: t('Size and maximum uploads setting mainly apply to web tickets.') }),
        info('i2', t('Global setting - can be disabled at department or email level.'), r),
        check('ticket_autoresponder', t('New Ticket'), t('Ticket Owner'), r), check('ticket_notice_active', t('New Ticket by Agent'), t('Ticket Owner'), r),
        check('message_autoresponder', t('New Message'), t('Submitter: Send receipt confirmation'), r),
        check('message_autoresponder_collabs', '', t('Participants: Send new activity notice'), r),
        check('overlimit_notice_active', t('Overlimit Notice'), t('Ticket Submitter'), r),
        info('i3', t('New Ticket Alert'), a), ...alert('ticket_alert', t('Status'), [['admin', adm], ['dept_manager', mgr], ['dept_members', mem], ['acct_manager', acct]], a),
        info('i4', t('New Message Alert'), a), ...alert('message_alert', t('Status'), [['laststaff', last], ['assigned', asg], ['dept_manager', mgr], ['acct_manager', acct]], a),
        info('i5', t('New Internal Activity Alert'), a), ...alert('note_alert', t('Status'), [['laststaff', last], ['assigned', asg], ['dept_manager', mgr]], a),
        info('i6', t('Ticket Assignment Alert'), a), ...alert('assigned_alert', t('Status'), [['staff', t('Assigned Agent')], ['team_lead', t('Team Lead')], ['team_members', t('Team Members')]], a),
        info('i7', t('Ticket Transfer Alert'), a), ...alert('transfer_alert', t('Status'), [['assigned', asg], ['dept_manager', mgr], ['dept_members', mem]], a),
        info('i8', t('Overdue Ticket Alert'), a), ...alert('overdue_alert', t('Status'), [['assigned', asg], ['dept_manager', mgr], ['dept_members', mem]], a),
        info('i9', t('System Alerts'), { ...a, text: t('System Errors') + ' ' + t('(enabled by default)') }),
        check('send_sql_errors', '', t('SQL errors'), a), check('send_login_errors', '', t('Excessive failed login attempts'), a),
      ]
    },
  },
  system: {
    title: () => t('System Settings and Preferences'),
    tabs: () => [['general', t('General')], ['datetime', t('Date and Time')], ['languages', t('System Languages')], ['files', t('Attachments')], ['updates', t('Updates')]],
    fields: (o) => {
      const g = { tab: 'general' }, d = { tab: 'datetime' }, l = { tab: 'languages' }, f = { tab: 'files' }, u = { tab: 'updates' }
      const custom = { ...d, when: ['date_formats', 'custom'] }
      const purge = [{ id: '0', name: t('Never Purge Logs') }, ...Array.from({ length: 12 }, (_, i) => ({ id: String(i + 1), name: i ? t('After %d months', i + 1) : t('After %d month', 1) }))]
      const zones = Intl.supportedValuesOf('timeZone')
      const size = (n: number) => ({ id: String(n), name: n < 1 << 20 ? `${n >> 10} kb` : `${Math.round((n / (1 << 20)) * 10) / 10} mb` })
      return [
        pick('isonline', t('Helpdesk Status'), [{ id: 1, name: t('Online') }, { id: 0, name: t('Offline') }], { ...g, num: true }),
        text('helpdesk_url', t('Helpdesk URL'), g), text('helpdesk_title', t('Helpdesk Name/Title'), g),
        pick('default_dept_id', t('Default Department'), o.default_dept_id, { ...g, none: t('Select Default Department'), zero: '' }),
        check('force_https', t('Force HTTPS'), t('Force all requests through HTTPS.'), g),
        num('autolock_minutes', t('Collision Avoidance Duration'), t('minutes'), g),
        pick('max_page_size', t('Default Page Size'), o.max_page_size, g),
        pick('log_level', t('Default Log Level'), pairs([['0', t('None (Disable Logger)')], ['3', t('DEBUG')], ['2', t('WARN')], ['1', t('ERROR')]]), g),
        pick('log_graceperiod', t('Purge Logs'), purge, g),
        check('enable_avatars', t('Show Avatars'), t('Show Avatars on thread view.'), g),
        check('enable_richtext', t('Enable Rich Text'), t('Enable html in thread entries and email correspondence.'), g),
        text('allow_iframes', t('Allow System iFrame'), { ...g, help: 'eg. https://domain.tld, *.domain.tld' }),
        text('embedded_domain_whitelist', t('Embedded Domain Whitelist'), { ...g, help: 'eg. domain.tld, sub.domain.tld' }),
        text('acl', t('ACL'), { ...g, help: 'eg. 192.168.1.1, 192.168.2.2, 192.168.3.3' }),
        pick('acl_backend', t('Apply To'), pairs([['0', t('Disabled')], ['1', t('All')], ['2', t('Client Portal')], ['3', t('Staff Panel')]]), g),
        info('i0', t('Theme Branding'), { ...g, text: t('Custom colors for the header and footer.') }),
        field('header_color', t('Header Color'), 'color', g), field('footer_color', t('Footer Color'), 'color', g),
        text('landing_image_url', t('Landing Image URL'), { ...g, help: t('Full URL for the image displayed on the homepage.') }),
        text('default_locale', t('Default Locale'), { ...d, help: t('Use Language Preference') }),
        pick('default_timezone', t('Default Time Zone'), ['UTC', ...zones].map((z) => ({ id: z, name: z.replaceAll('/', ' / ') })), d),
        pick('date_formats', t('Date and Time Format'), pairs([['', t('Locale Defaults')], ['24', t('Locale Defaults, 24-hour Time')], ['custom', `— ${t('Advanced')} —`]]), d),
        text('time_format', t('Time Format'), custom), text('date_format', t('Date Format'), custom),
        text('datetime_format', t('Date and Time Format'), custom), text('daydatetime_format', t('Day, Date and Time Format'), custom),
        pick('schedule_id', `${t('Default')} ${t('Schedule')}`, o.schedule_id, d),
        pick('system_language', t('Primary Language'), o.system_language, l),
        field('secondary_langs', t('Secondary Languages'), 'multi', { ...l, options: o.system_language ?? [] }),
        info('i1', t('Language-Specific Logos'), { ...l, text: t('Configure custom logo URLs for each language (leave empty to use default logo)') }),
        ...(o.system_language ?? []).map((c: Choice) => text('lang_logo_' + c.id, c.name, { ...l, help: `https://example.com/logo-${c.id}.png` })),
        pick('default_storage_bk', t('Store Attachments'), o.default_storage_bk, f),
        pick('max_file_size', t('Agent Maximum File Size'), [262144, 524288, 1 << 20, 2 << 20, 4 << 20, 8 << 20, 16 << 20, 32 << 20].map(size), f),
        check('files_req_auth', t('Login required'), t('Require login to view any attachments'), f),
        check('update_check', t('New Version Notice'), t('Tell administrators when a new version is available'), u),
      ]
    },
  },
}

const PAGE_TITLES: Record<string, () => string> = {
  'registration-staff': () => t('Agent Welcome Email'), 'banner-staff': () => t('Sign-in Login Banner'), 'pwreset-staff': () => t('Password Reset Email'),
  'email2fa-staff': () => t('Two Factor Authentication Email'), 'access-link': () => t('Guest Ticket Access'), 'banner-client': () => t('Sign-In Page'),
  'pwreset-client': () => t('Password Reset Email'), 'registration-confirm': () => t('Please Confirm Email Address Page'),
  'registration-client': () => t('Account Confirmation Email'), 'registration-thanks': () => t('Account Confirmed Page'),
}

// ---- the company profile and its pictures

const PLACES: [string, string][] = [['selected-logo', 'client_logo_id'], ['selected-logo-scp', 'staff_logo_id'], ['selected-logo-dark', 'staff_dark_logo_id'], ['selected-backdrop', 'staff_backdrop_id']]
const DEFAULT_PICTURES = { client: '/assets/default/images/logo.png', staff: '/scp/images/ost-logo.png', backdrop: '/scp/images/login-headquarters.jpg' }
const logoSet = (d: Any) => ({ logos: d.logos, backdrops: d.backdrops, defaults: DEFAULT_PICTURES })

async function company() {
  const [d, pictures] = await Promise.all([api('GET', '/settings/pages'), api('GET', '/settings/logo')])
  const o = d.options
  const basic = { tab: 'basic' }, site = { tab: 'site' }
  const values: Any = { ...d.values }
  for (const [screen, key] of PLACES) values[screen] = String(pictures.values[key] ?? 0)
  return {
    isNew: false, title: t('Company Profile'), csrf: '', values, extra: { logos: logoSet(pictures) },
    tabs: [['basic', t('Basic Information')], ['site', t('Site Pages')], ['logos', t('Logos')], ['backdrops', t('Login Backdrop')]],
    fields: [
      text('company_name', t('Company Name'), basic), text('company_website', t('Website'), basic), text('company_phone', t('Phone Number'), basic),
      field('company_address', t('Address'), 'textarea', basic),
      pick('landing_page_id', t('Landing Page'), o.landing_page_id, { ...site, none: t('Select Landing Page'), zero: '' }),
      pick('offline_page_id', t('Offline Page'), o.offline_page_id, { ...site, none: t('Select Offline Page'), zero: '' }),
      pick('thank-you_page_id', t('Default Thank-You Page'), o['thank-you_page_id'], { ...site, none: t('Select Thank-You Page'), zero: '' }),
    ],
  }
}

export async function settings(res: string) {
  if (res === 'setpages') return company()
  const name = res.slice(3), group = GROUPS[name]
  if (!group) return undefined
  const [d] = await Promise.all([api('GET', `/settings/${name}`), agentZone()])
  const fields = group.fields(d.options, d)
  const values: Any = { ...d.values }
  for (const f of fields) {
    if (f.type !== 'select') continue
    if (typeof values[f.k] === 'boolean') values[f.k] = values[f.k] ? 1 : 0
    else if (f.num) values[f.k] = Number(values[f.k]) || 0
    // a value that is not set shows as the first choice
    else if (f.none === undefined && f.options.length && !f.options.some((c: Choice) => String(c.id) === String(values[f.k]))) values[f.k] = f.options.some((c: Choice) => c.id === '0') ? '0' : f.options[0].id
  }
  if (name === 'system') for (const c of d.options.system_language ?? []) values['lang_logo_' + c.id] = d.values.lang_logos?.[c.id] ?? ''
  delete values.lang_logos
  const extra: Any = {}
  if (d.pages) extra.pages = d.pages.map((p: Any) => ({ id: p.id, title: PAGE_TITLES[p.type]?.() ?? p.type, notes: p.notes, updated: dt(p.updated) }))
  if (d.attachment_field) extra.fieldConfig = d.attachment_field
  if (d.queues) {
    extra.queues = d.queues.map((q: Any) => ({ ...q, creator: t('SYSTEM'), status: q.disabled ? t('Disabled') : t('Active'), created: dt(q.created) }))
    values.qsort = d.values.queue_order
    delete values.queue_order
  }
  return { isNew: false, title: group.title(), tabs: group.tabs?.(), fields, values, extra, csrf: '' }
}

export async function saveSettings(res: string, body: Any): Promise<Saved> {
  const name = res.slice(3)
  const { id: _id, ...v } = body
  if (name === 'pages') {
    const places = Object.fromEntries(PLACES.map(([screen, key]) => [key, Number(v[screen]) || 0]))
    for (const [screen] of PLACES) delete v[screen]
    await api('PUT', '/settings/pages', v)
    await api('PATCH', '/settings/logo', places)
    return { ok: true, message: t('Successfully updated %s.', t('Company Profile')) }
  }
  const fields = GROUPS[name]!.fields({}, {})
  for (const f of fields) if (f.type === 'select' && (f.k.endsWith('_active') || f.k === 'isonline')) v[f.k] = !!v[f.k]
  if (name === 'system') {
    const logos: Any = {}
    for (const k of Object.keys(v)) if (k.startsWith('lang_logo_')) { logos[k.slice(10)] = v[k]; delete v[k] }
    v.lang_logos = logos
  }
  if ('qsort' in v) { v.queue_order = v.qsort; delete v.qsort }
  await api('PUT', `/settings/${name}`, v)
  return { ok: true, message: t('Successfully updated %s.', GROUPS[name]!.title()) }
}

export async function uploadLogo(body: Any, files: File[]) {
  const form = new FormData()
  form.append('file', files[0]!)
  form.append('kind', String(body.kind))
  return { ok: true, logos: logoSet(await api('PUT', '/settings/logo', form)) }
}
export const deleteLogo = async (body: Any) => ({ ok: true, logos: logoSet(await api('DELETE', '/settings/logo', { id: body.id })) })

export const queueMass = (body: Any) => bulk('/queues/bulk', body)
