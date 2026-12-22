// The ticket queue editor on /api/v1/queues, in the shape QueueEdit.tsx reads.
import { t } from './i18n'
import { type Any, api, type Saved } from './manageData'

const METHODS: Record<string, () => string> = {
  set: () => t('has a value'), nset: () => t('does not have a value'), includes: () => t('includes'), '!includes': () => t('does not include'),
  assigned: () => t('assigned'), '!assigned': () => t('unassigned'), equal: () => t('is'), nequal: () => t('is not'), contains: () => t('contains'),
  match: () => t('matches'), before: () => t('before'), after: () => t('after'), between: () => t('between'), period: () => t('period'),
  past: () => t('in the past'), future: () => t('in the future'), ndaysago: () => t('in the last'), ndays: () => t('in the next'),
  distpast: () => t('more than ... ago'), distfut: () => t('more than ... from now'), greater: () => t('greater than'), less: () => t('less than'),
}
const PERIODS: Record<string, () => string> = {
  td: () => t('Today'), yd: () => t('Yesterday'), tw: () => t('This Week'), tm: () => t('This Month'), tq: () => t('This Quarter'),
  ty: () => t('This Year'), lw: () => t('Last Week'), lm: () => t('Last Month'), lq: () => t('Last Quarter'), ly: () => t('Last Year'),
}
const UNITS: Record<string, () => string> = { m: () => t('months'), w: () => t('weeks'), d: () => t('days'), h: () => t('hours'), i: () => t('minutes') }
const FILTERS: Record<string, () => string> = {
  '': () => t('None'), 'link:ticket': () => t('Ticket link'), 'link:ticketP': () => t('Ticket link with preview'), 'link:user': () => t('User link'),
  'link:org': () => t('Organization link'), 'date:full': () => t('Date and time'), 'date:human': () => t('Relative date'),
}
const TRUNCATE: Record<string, () => string> = { wrap: () => t('Wrap Lines'), ellipsis: () => t('Add Ellipsis'), clip: () => t('Clip Text'), lclip: () => t('Clip Beginning Text') }
const named = (map: Record<string, () => string>, c: Any) => ({ id: c.id, name: map[c.id]?.() ?? c.name })

const widgetIn = (m: Any, f: Any, o: Any) => {
  if (m.widget === 'multi') return { w: 'multi', choices: f.choices }
  if (m.widget === 'period') return { w: 'select', choices: o.periods.map((c: Any) => named(PERIODS, c)) }
  if (m.widget === 'span') return { w: 'ndays', choices: o.units.map((c: Any) => named(UNITS, c)) }
  return { w: m.widget }
}
const fieldsOf = (o: Any) => o.fields.map((f: Any) => ({ path: f.path, label: f.label, methods: f.methods.map((m: Any) => ({ id: m.id, name: METHODS[m.id]?.() ?? m.name, in: widgetIn(m, f, o) })) }))

/** The criteria in words, one per line. */
function describe(values: Any, fields: Any[]) {
  const lines = values.criteria.map((r: Any) => {
    const f = fields.find((x) => x.path === r.path), m = f?.methods.find((x: Any) => x.id === r.method)
    const one = (v: unknown) => m?.in.choices?.find((c: Any) => c.id === v)?.name ?? String(v ?? '')
    const v = r.value
    const shown = Array.isArray(v) ? v.map(one).join(', ') : v && typeof v === 'object'
      ? ('until' in v ? `${v.until} ${one(v.int)}` : `${v.left} – ${v.right}`) : m?.in.w === 'none' ? '' : one(v)
    return `${f?.label ?? r.path} ${m?.name ?? r.method} ${shown}`.trim()
  })
  if (values.keywords) lines.push(`${t('Keywords')}: ${values.keywords}`)
  return lines.join('\n')
}

// column and sort definitions are shared by every queue, but their address names one
let anyQueue = 0

export async function queueItem(p: Any) {
  const id = Number(p.id) || 0
  const from = [p.parent && `parent=${p.parent}`, p.clone && `clone=${p.clone}`].filter(Boolean).join('&')
  const d = await api('GET', id ? `/queues/${id}` : `/queues/form?${from}`)
  const v = d.values, o = d.options, fields = fieldsOf(o)
  anyQueue = v.id ?? o.parents[0]?.id ?? anyQueue
  const parent = v.parent_id ? await api('GET', `/queues/${v.parent_id}`) : null
  const nameOf = (list: Any[], key: unknown) => list.find((x) => String(x.id ?? x.path) === String(key))?.name ?? ''
  const fieldLabel = (path: string) => fields.find((f: Any) => f.path === path)?.label ?? ''
  const parentName = v.parent_id ? nameOf(o.parents, v.parent_id) : ''
  const conditions = v.conditions.map((c: Any) => ({ path: c.path, method: c.method, value: c.value, props: c.styles }))
  return {
    isNew: !id, id, name: v.name, full: parentName ? `${parentName} / ${v.name}` : v.name, parent_id: v.parent_id, parents: o.parents,
    parentCriteria: parent ? describe(parent.values, fields) : '', parentFilter: parent ? fieldLabel(parent.values.filter) : '',
    parentSort: parent ? nameOf(parent.options.sorts, parent.values.sort_id) : '',
    describe: describe(v, fields), ownFilter: fieldLabel(v.filter), ownSort: nameOf(o.sorts, v.sort_id),
    filter: v.filter, filters: fields.map((f: Any) => ({ id: f.path, name: f.label })), sort_id: v.sort_id, sortOptions: o.sorts,
    fields, criteria: v.criteria, keywords: v.keywords, conditions,
    properties: Object.entries(o.styles).map(([name, allowed]) => ({ name, choices: Array.isArray(allowed) ? allowed.map((x) => ({ id: x, name: x })) : null })),
    columns: { inherit: v.inherit_columns, rows: v.columns, standard: (parent?.values.columns ?? []).map((c: Any) => ({ heading: c.heading, name: c.name })), available: o.columns },
    sorting: { inherit: v.inherit_sorting, selected: v.sorts, available: o.sorts },
    exports: { inherit: v.inherit_exports, rows: v.exports, available: o.export_fields.map((x: Any) => ({ path: x.id, name: x.name })) },
    csrf: 'session',
  }
}

const sent = (b: Any) => ({
  name: b.name, parent_id: b.parent_id, filter: b.filter, sort_id: b.sort_id, keywords: b.keywords,
  criteria: b.criteria.map((r: Any) => ({ path: r.path, method: r.method, value: r.value })),
  conditions: b.conditions.map((r: Any) => ({ path: r.path, method: r.method, value: r.value, styles: Object.fromEntries(Object.entries(r.props ?? {}).filter(([, x]) => x)) })),
  inherit_columns: b.inherit_columns, columns: b.columns.map((c: Any) => ({ id: c.id, heading: c.heading, width: c.width, sortable: c.sortable })),
  inherit_sorting: b.inherit_sorting, sorts: b.sorts, inherit_exports: b.inherit_exports,
  exports: b.exports.map((x: Any) => ({ path: x.path, heading: x.heading })),
})

export async function saveQueue(body: Any): Promise<Saved> {
  try {
    const d = body.id ? await api('PATCH', `/queues/${body.id}`, sent(body)) : await api('POST', '/queues', sent(body))
    return { ok: true, id: d.values.id, message: body.id ? t('Successfully updated %s', d.values.name) : t('Successfully added %s', d.values.name) }
  } catch (e) {
    // "criteria.2" and the like belong to the whole list on the screen
    const errors = (e as { errors?: Record<string, string[]> }).errors
    if (errors) (e as { errors?: unknown }).errors = Object.fromEntries(Object.entries(errors).map(([k, x]) => [k.split('.')[0], x]))
    throw e
  }
}

export async function previewQueue(body: Any) {
  const d = await api('POST', '/queues/preview', { ...sent(body), ...(body.id ? { id: body.id } : {}) })
  return { head: d.head, rows: d.rows, criteria: '' }
}

const options = (list: Any[], map?: Record<string, () => string>) => list.map((c) => (map ? named(map, c) : c))

export async function column(id: number) {
  const d = await api('GET', `/queues/${anyQueue}/columns/${id}`)
  const o = d.options
  const { id: _id, ...values } = d.values
  return {
    csrf: 'session', values,
    fields: [
      { k: 'name', label: t('Name'), type: 'text' },
      { k: 'primary', label: t('Primary Data Source'), type: 'select', options: o.sources },
      { k: 'secondary', label: t('Secondary Data Source'), type: 'select', options: o.sources },
      { k: 'filter', label: t('Link'), type: 'select', options: options(o.filter, FILTERS) },
      { k: 'truncate', label: t('Text Overflow'), type: 'select', options: options(o.truncate, TRUNCATE) },
    ],
  }
}
export async function saveColumn(body: Any) {
  const { id, ...values } = body
  const d = await api('PUT', `/queues/${anyQueue}/columns/${id || 0}`, values)
  return { ok: true as const, id: d.values.id, name: d.values.name }
}

export async function sorting(id: number) {
  const d = await api('GET', `/queues/${anyQueue}/sorts/${id}`)
  return { csrf: 'session', name: d.values.name, rows: d.values.rows, fields: d.options.fields, index: '' }
}
export async function saveSorting(body: Any) {
  const d = await api('PUT', `/queues/${anyQueue}/sorts/${body.id || 0}`, { name: body.name, rows: body.rows })
  return { ok: true as const, id: d.values.id, name: d.values.name }
}
