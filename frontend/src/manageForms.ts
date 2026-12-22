// Custom forms, custom lists, the settings of one field and the items of a list, on /api/v1.
import { t } from './i18n'
import { agentZone } from './tickets'
import { type Any, api, bulk, check, dt, field, fieldType, type Params, type Saved, select, type Spec, word, words } from './manageData'

const MODES: Record<string, () => string> = {
  a: () => t('Optional'), b: () => t('Required'), c: () => t('Required for EndUsers'), d: () => t('Required for Agents'),
  e: () => t('Internal, Optional'), f: () => t('Internal, Required'), g: () => t('For EndUsers Only'),
}
const modeName = (m: string) => MODES[m]?.() ?? ''

const typeGroup = (id: string) => (id.startsWith('list-') ? t('Custom Lists') : ['priority', 'department', 'assignee'].includes(id) ? t('Built-in Lists') : t('Basic Fields'))

function editor(fields: Any[], types: Any[], isList: boolean) {
  return {
    editor: true, isList, notes: !isList, newCount: 2,
    fields: fields.map((f) => ({
      id: f.id, label: f.label, type: f.type, name: f.name, sort: f.sort, vis: isList ? '' : modeName(f.mode), can: f.can_delete,
      typeLocked: !f.can_change_type, nameLocked: !f.can_rename, config: true,
    })),
    types: types.map((c) => ({ id: String(c.id), name: fieldType(String(c.id), c.name), group: typeGroup(String(c.id)), add: true })),
    modes: isList ? [] : Object.entries(MODES).map(([id, name]) => ({ id, name: name() })),
  }
}

// the rows of the editor as the API's fields; `index` says which screen row each one came from, for its errors
function fieldRows(v: Any, isList: boolean) {
  const rows: Any[] = [], index: string[] = []
  for (const r of (v.fieldrows ?? []) as Any[]) {
    rows.push(r.remove ? { id: r.id, delete: true, delete_data: !!r.deldata } : { id: r.id, label: r.label, type: r.type, name: r.name, sort: r.sort })
    index.push('f' + r.id)
  }
  ;((v.newfields ?? []) as Any[]).forEach((r, i) => {
    if (!String(r.label ?? '').trim()) return
    rows.push({ label: r.label, type: r.type || 'text', name: r.name ?? '', ...(r.sort ? { sort: Number(r.sort) } : {}), ...(isList ? {} : { mode: r.vis || 'a' }) })
    index.push('n' + i)
  })
  delete v.fields; delete v.fieldrows; delete v.newfields
  return { rows, index }
}

/** Saves a form or list, naming the field errors after the editor's rows. */
export async function saveEditor(path: string, body: Any, isList: boolean): Promise<Saved> {
  const { id, ...v } = body
  const edited = v.fieldrows !== undefined
  const { rows, index } = fieldRows(v, isList)
  try {
    const d = await api(id ? 'PATCH' : 'POST', id ? `/${path}/${id}` : `/${path}`, edited ? { ...v, fields: rows } : v)
    return { ok: true, id: d.values?.id, message: id ? t('Successfully updated') : t('Successfully added') }
  } catch (e) {
    const errors = (e as { errors?: Record<string, string[]> }).errors
    if (errors) {
      (e as { errors?: Record<string, string[]> }).errors = Object.fromEntries(Object.entries(errors).map(([k, m]) => {
        const at = /^fields\.(\d+)\./.exec(k)
        return [at ? index[Number(at[1])]! : k, m]
      }))
    }
    throw e
  }
}

export const form: Spec = {
  path: 'forms', title: () => t('Custom Forms'), add: () => t('Add New Custom Form'), acts: ['delete'],
  cols: () => [['name', t('Name'), 'title'], ['type', t('Type'), 'type'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ name: r.title, type: r.built_in ? t('Built-in Forms') : t('Custom Forms'), updated: dt(r.updated) }),
  fields: () => [field('title', t('Title'), 'text'), field('instructions', t('Instructions'), 'rich')],
  extra: (d, o) => editor(d.fields ?? [], o.type, false),
}

export const list: Spec = {
  path: 'lists', title: () => t('Custom Lists'), add: () => t('Add New Custom List'), acts: ['delete'],
  cols: () => [['name', t('List Name'), 'name'], ['created', t('Created'), 'created'], ['updated', t('Last Updated'), 'updated']],
  row: (r) => ({ name: `${r.name} (${r.items})`, created: dt(r.created), updated: dt(r.updated) }),
  fields: (o, isNew, d) => {
    const fixed = !isNew && !d.can?.edit
    return [
      field('name', t('Name'), fixed ? 'readonly' : 'text'), field('name_plural', t('Plural Name'), fixed ? 'readonly' : 'text'),
      select('sort_mode', t('Sort Order'), (o.sort_mode ?? []).map((c: Any) => ({ id: c.id, name: c.id === 'SortCol' ? t('Manually Sorted') : c.id === 'Alpha' ? t('Alphabetical') : t('Alphabetical (Reversed)') }))),
      field('notes', t('Internal Notes'), 'rich'),
    ]
  },
  extra: (d, o) => (d.can
    ? { ...editor(d.fields ?? [], o.field_type, true), items: true, abbrev: d.can.abbreviation, allowAdd: d.can.add, manual: d.values.sort_mode === 'SortCol', plural: d.values.name_plural }
    : { editor: false }),
}

// ---- the settings of one field

const SETTINGS: Record<string, () => string> = {
  size: () => t('Size'), length: () => t('Max Length'), validator: () => t('Validator'), regex: () => t('Regular Expression'),
  'validator-error': () => t('Validation Error'), placeholder: () => t('Placeholder'), cols: () => t('Width (chars)'), rows: () => t('Height (rows)'),
  html: () => t('HTML'), ext: () => t('Extension'), digits: () => t('Minimum length'), format: () => t('Display format'), desc: () => t('Description'),
  choices: () => t('Choices'), default: () => t('Default'), prompt: () => t('Prompt'), multiselect: () => t('Multiselect'), time: () => t('Time'),
  gmt: () => t('Timezone Aware'), min: () => t('Earliest'), max: () => t('Latest'), future: () => t('Allow Future Dates'),
  autodetect: () => t('Auto Detect'), attachments: () => t('Enable Attachments'), mimetypes: () => t('Restrict by File Type'),
  extensions: () => t('Additional File Type Filters'), strictmimecheck: () => t('Strict Mime Type Check'), content: () => t('Content'), widget: () => t('Widget'),
}
const FILE_SETTINGS: Record<string, () => string> = { size: () => t('Maximum File Size'), max: () => t('Maximum Files') }
const BOOLS = ['html', 'ext', 'multiselect', 'time', 'gmt', 'future', 'autodetect', 'attachments', 'strictmimecheck']
const NUMBERS = ['size', 'length', 'cols', 'rows', 'digits']
const LONG = ['choices', 'extensions']
const TOGGLES: [string, () => string, () => string][] = [
  ['enabled', () => t('Enabled'), () => t('Enabled')], ['visible_to_users', () => t('Visible'), () => t('For EndUsers')],
  ['visible_to_agents', () => '', () => t('For Agents')], ['required_for_users', () => t('Required'), () => t('For EndUsers')],
  ['required_for_agents', () => '', () => t('For Agents')], ['editable_by_users', () => t('Editable'), () => t('For EndUsers')],
  ['editable_by_agents', () => '', () => t('For Agents')], ['required_to_close', () => t('Data Integrity'), () => t('Require entry to close a thread')],
]

const formOf = async (p: Params | Any) => (p.res === 'list' ? (await api('GET', `/lists/${p.id}`)).form_id : p.id)

export async function fieldConfig(p: Params) {
  const d = await api('GET', `/forms/${await formOf(p)}/fields/${p.xid}/configuration`)
  const data = !['break', 'info'].includes(d.type)
  const setup = Object.keys(d.configuration).map((k) => {
    const label = (d.type === 'files' && FILE_SETTINGS[k]?.()) || SETTINGS[k]?.() || k
    const more = { tab: 'setup' }
    if (k === 'mimetypes') return field(k, label, 'multi', { ...more, options: d.options[k] })
    if (d.options[k]) return field(k, label, 'select', { ...more, options: d.options[k] })
    if (BOOLS.includes(k)) return check(k, label, label, more)
    return field(k, label, k === 'content' ? 'rich' : LONG.includes(k) ? 'textarea' : NUMBERS.includes(k) || (d.type === 'files' && k === 'max') ? 'number' : 'text', more)
  })
  const toggles = TOGGLES.filter(([k]) => data || !/required|editable/.test(k)).filter(([k]) => k !== 'required_to_close' || !d.locked.includes(k))
  return {
    isNew: false, title: `${t('Field Configuration')} — ${d.label}`, csrf: '', tabs: [['setup', t('Field Setup')], ['settings', t('Settings')]],
    fields: [...setup, field('hint', t('Help Text'), 'textarea', { tab: 'setup' }),
      ...toggles.map(([k, label, text]) => check('f_' + k, label(), text(), { tab: 'settings', disabled: d.locked.includes(k) }))],
    values: { ...d.configuration, hint: d.hint, ...Object.fromEntries(Object.entries(d.flags).map(([k, on]) => ['f_' + k, on])) },
  }
}

export async function saveFieldConfig(body: Any): Promise<Saved> {
  const { id, xid, res, code: _code, hint, ...v } = body
  const configuration: Any = {}, flags: Any = {}
  for (const [k, value] of Object.entries(v)) if (k.startsWith('f_')) flags[k.slice(2)] = !!value; else configuration[k] = value
  await api('PUT', `/forms/${await formOf({ id, res })}/fields/${xid}/configuration`, { hint, configuration, flags })
  return { ok: true, message: t('Field successfully updated') }
}

// ---- the items of a list

const PAGE = 25
const shownValue = (v: unknown): string => (v === null || v === undefined ? '' : typeof v === 'object' ? Object.values(v as Any).join(', ') : v === true ? t('Yes') : String(v))

export async function listItems(p: Params) {
  const d = await api<{ results: Any[]; fields: Any[] }>('GET', `/lists/${p.id}/items`)
  const pages = Math.max(1, Math.ceil(d.results.length / PAGE))
  const at = Math.min(pages, Number(p.p) || 1)
  return {
    total: d.results.length, pages, heads: d.fields.map((f) => f.label),
    rows: d.results.slice((at - 1) * PAGE, at * PAGE).map((i) => ({
      id: i.id, value: i.value, abbrev: i.abbreviation ?? '', enabled: i.enabled, sort: i.sort,
      props: d.fields.map((f) => shownValue(i.properties?.[String(f.id)])), deletable: !i.internal,
    })),
  }
}

// "key:value" lines of a choices property
const lines = (text: string) => text.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => { const [id, ...rest] = l.split(':'); return { id: id!.trim(), name: (rest.join(':') || id!).trim() } })

export async function listItem(p: Params) {
  const [d, owner] = await Promise.all([api('GET', p.xid ? `/lists/${p.id}/items/${p.xid}` : `/lists/${p.id}/items/form`), api('GET', `/lists/${p.id}`), agentZone()])
  const v = d.values
  const statuses = !!owner.is_status_list
  const fields = [field('value', t('Value'), 'text')]
  const values: Any = { value: v.value }
  if (statuses) {
    fields.push(select('state', t('State'), [{ id: 'open', name: t('Open') }, { id: 'closed', name: t('Closed') }]), field('description', t('Description'), 'textarea'))
    values.state = v.state; values.description = v.description
  } else if (owner.can.abbreviation) {
    fields.push(field('abbreviation', t('Abbreviation'), 'text'))
    values.abbreviation = v.abbreviation
  }
  for (const f of d.fields as Any[]) {
    const k = 'p_' + f.id, held = v.properties?.[String(f.id)]
    if (f.type === 'bool') { fields.push(check(k, f.label, f.label)); values[k] = !!held && held !== '0'; continue }
    if (f.type === 'choices') {
      const c = (await api('GET', `/forms/${owner.form_id}/fields/${f.id}/configuration`)).configuration
      const multi = !!c.multiselect
      fields.push(field(k, f.label, multi ? 'multi' : 'select', { options: words(lines(c.choices ?? '')), ...(multi ? {} : { none: t('Select'), zero: '' }) }))
      const chosen = held && typeof held === 'object' ? Object.keys(held) : held ? String(held).split(',') : []
      values[k] = multi ? chosen : chosen[0] ?? ''
      continue
    }
    fields.push(field(k, f.label, f.type === 'memo' ? 'textarea' : f.type === 'datetime' ? 'date' : 'text'))
    values[k] = typeof held === 'string' || typeof held === 'number' ? String(held) : ''
  }
  return { isNew: !p.xid, title: p.xid ? v.value : `${word(owner.values.name)} — ${t('Add New Item')}`, csrf: '', fields, values }
}

export async function saveListItem(body: Any): Promise<Saved> {
  const { id, xid, res: _res, code: _code, ...v } = body
  const data: Any = {}, properties: Any = {}
  for (const [k, value] of Object.entries(v)) if (k.startsWith('p_')) properties[k.slice(2)] = value; else data[k] = value
  await api(xid ? 'PATCH' : 'POST', xid ? `/lists/${id}/items/${xid}` : `/lists/${id}/items`, { ...data, ...(Object.keys(properties).length ? { properties } : {}) })
  return { ok: true, message: t('Successfully updated') }
}

export async function listItemsMass(body: Any): Promise<Saved> {
  if (body.action !== 'sort') return bulk(`/lists/${body.id}/items/bulk`, { action: body.action, ids: body.ids })
  for (const [item, sort] of Object.entries(body.sorts as Record<string, string>)) await api('PATCH', `/lists/${body.id}/items/${item}`, { sort: Number(sort) || 0 })
  return { ok: true }
}

export async function importItems(body: Any, files: File[]): Promise<Saved> {
  const d = await api<{ imported: number }>('POST', `/lists/${body.id}/items/import`, { csv: files[0] ? await files[0].text() : String(body.pasted ?? '') })
  return { ok: true, message: t('Successfully imported %1$d %2$s', d.imported, t('list items')) }
}
