// The knowledge base and canned responses of /api/v1, in the shapes the screens use. Used when there is a Django session.
import { django } from './django'
import { t } from './i18n'
import { pictures, upload } from './tickets'
import type { CannedForm, CannedRow, CatForm, CatRow, FaqForm, FaqPage, KbCategory, KbData, KbFaqRow, Langs } from './api'

type Trans<T> = Record<string, T>
type DjFile = { id: number; file: number; name: string; size: number; url: string }
type DjCategory = {
  id: number; name: string; full_name: string; visibility: string; public: number; articles: number; updated: string; parent: number | null
  description: string; children?: DjCategory[]; top?: { id: number; question: string }[]
}
type DjLangs = { primary: string; others: string[] }
const word: Record<string, () => string> = { Public: () => t('Public'), Private: () => t('Private'), Internal: () => t('Internal'), Featured: () => t('Featured') }
const seen = (v: string) => word[v]?.() ?? v
const language = (code: string) => new Intl.DisplayNames([document.documentElement.lang || 'en'], { type: 'language' }).of(code.replace('_', '-')) ?? code
const langs = (l: DjLangs): Langs => ({ primary: language(l.primary), others: l.others.map((code) => ({ code, name: language(code) })) })
const kept = (files: DjFile[]) => files.map((f) => ({ fileId: f.file, name: f.name, size: f.size }))

const category = (c: DjCategory): KbCategory => ({
  id: c.id, name: c.name, fullName: c.full_name, type: seen(c.visibility), public: c.public, faqs: c.articles, updated: c.updated,
  parent: c.parent ?? 0, description: c.description, children: c.children?.map(category), top: c.top,
})
const faqRow = (r: KbFaqRow): KbFaqRow => ({ ...r, visibility: seen(r.visibility) })

export async function home(p: { cid?: number; q?: string; topic?: number }): Promise<KbData | undefined> {
  const q = new URLSearchParams(Object.entries({ category: p.cid, q: p.q, topic: p.topic }).filter(([, v]) => v).map(([k, v]) => [k, String(v)]))
  const d = await django<Omit<KbData, 'categories' | 'category' | 'faqs' | 'recent'> & { categories?: DjCategory[]; category?: DjCategory; articles?: KbFaqRow[]; recent?: KbFaqRow[] }>('GET', '/kb?' + q)
  return d && {
    mode: d.mode, can: d.can, filters: d.filters, csrf: '',
    categories: d.categories?.map(category), category: d.category && category(d.category), faqs: d.articles?.map(faqRow), recent: d.recent?.map(faqRow),
  }
}

// ---- articles

type DjFaq = Omit<FaqPage, 'html' | 'attachments' | 'csrf' | 'category'> & { answer: string; category: FaqPage['category']; attachments: DjFile[] }
const faqPage = (d: DjFaq): FaqPage => {
  const { answer, ...rest } = d
  return { ...rest, html: answer, visibility: seen(d.visibility), attachments: d.attachments.map((a) => ({ id: a.id, fileId: a.file, name: a.name, size: a.size, url: a.url })), csrf: '' }
}

export async function faq(id: number): Promise<FaqPage | undefined> {
  const d = await django<DjFaq>('GET', `/kb/faqs/${id}`)
  return d && faqPage(d)
}

type DjFaqForm = {
  categories: { id: number; name: string }[]; topics: { id: number; name: string }[]; languages: DjLangs
  values: { id: number; question: string; answer: string; notes: string; category: number; visibility: number; topics: number[]; files: DjFile[]; translations: Trans<{ question: string; answer: string }> } | null
}

export async function faqForm(id?: number): Promise<FaqForm | undefined> {
  const d = await django<DjFaqForm>('GET', `/kb/faqs/form${id ? `?id=${id}` : ''}`)
  const v = d?.values
  return d && {
    categories: d.categories.map((c) => ({ id: c.id, name: c.name.replace(/\((Public|Private)\)$/, (_m, w: string) => `(${seen(w)})`) })),
    topics: d.topics, langs: langs(d.languages),
    values: v ? { id: v.id, question: v.question, answer: v.answer, notes: v.notes, category_id: v.category, ispublished: v.visibility, topics: v.topics, files: kept(v.files), trans: v.translations } : null,
  }
}

export async function saveFaq(p: { id?: number; question: string; answer: string; notes: string; category_id: number; ispublished: number; topics: number[]; keep: number[]; trans: Trans<{ question: string; answer: string }> }, files: File[]) {
  const sent = await pictures(p.answer)
  const d = await django<{ id: number }>(p.id ? 'PATCH' : 'POST', p.id ? `/kb/faqs/${p.id}` : '/kb/faqs', {
    question: p.question, answer: sent.html, notes: p.notes, category: p.category_id, visibility: p.ispublished, topics: p.topics,
    keep_files: p.keep, new_files: [...await upload(files), ...sent.tokens], translations: p.trans,
  })
  return { ok: true, id: d!.id }
}

export async function faqAct(id: number, action: 'publish' | 'unpublish' | 'delete') {
  if (action === 'delete') {
    const before = (await faq(id))!
    await django('DELETE', `/kb/faqs/${id}`)
    return { ok: true, deleted: true, category: before.category?.id }
  }
  return { ok: true, faq: faqPage((await django<DjFaq>('PATCH', `/kb/faqs/${id}`, { visibility: action === 'publish' ? 1 : 0 }))!) }
}

// ---- categories

const CAT_SORTS: Record<string, string> = { type: 'visibility', faqs: 'articles' }

export async function categories(p: { sort?: string; dir?: string }): Promise<{ rows: CatRow[]; sort: string; dir: 'asc' | 'desc'; csrf: string } | undefined> {
  const sort = p.sort || 'name'
  const dir = p.dir === 'desc' ? 'desc' : 'asc'
  const d = await django<{ results: DjCategory[] }>('GET', `/kb/categories?ordering=${dir === 'desc' ? '-' : ''}${CAT_SORTS[sort] ?? sort}`)
  return d && { rows: d.results.map(category), sort, dir, csrf: '' }
}

type DjCatForm = {
  parents: { id: number; name: string }[]; languages: DjLangs
  values: { id: number; name: string; visibility: number; parent: number | null; description: string; notes: string; translations: Trans<{ name: string; description: string }> } | null
}

export async function categoryForm(id?: number): Promise<CatForm | undefined> {
  const d = await django<DjCatForm>('GET', id ? `/kb/categories/${id}` : '/kb/categories/form')
  const v = d?.values
  return d && {
    parents: d.parents, langs: langs(d.languages),
    values: v ? { id: v.id, name: v.name, ispublic: v.visibility, pid: v.parent ?? 0, description: v.description, notes: v.notes, trans: v.translations } : null,
  }
}

export async function saveCategory(p: { id?: number; name: string; ispublic: number; pid: number; description: string; notes: string; trans: Trans<{ name: string; description: string }> }) {
  const d = await django<{ values: { id: number } }>(p.id ? 'PATCH' : 'POST', p.id ? `/kb/categories/${p.id}` : '/kb/categories', {
    name: p.name, visibility: p.ispublic, parent: p.pid || null, description: p.description, notes: p.notes, translations: p.trans,
  })
  return { ok: true, id: d!.values.id }
}

export async function categoriesAct(action: 'public' | 'private' | 'delete', ids: number[]) {
  let done = 0
  let why: unknown
  for (const id of ids) {
    try {
      if (action === 'delete') await django('DELETE', `/kb/categories/${id}`)
      else await django('PATCH', `/kb/categories/${id}`, { visibility: action === 'public' ? 1 : 0 })
      done++
    } catch (e) { why = e }
  }
  if (!done) throw why
  return { ok: true, done, failed: ids.length - done }
}

// ---- canned responses

const CANNED_SORTS: Record<string, string> = { dept: 'department' }

export async function cannedList(p: { sort?: string; dir?: string }): Promise<{ rows: CannedRow[]; sort: string; dir: 'asc' | 'desc'; csrf: string } | undefined> {
  const sort = p.sort || 'title'
  const dir = p.dir === 'desc' ? 'desc' : 'asc'
  const d = await django<{ results: CannedRow[] }>('GET', `/canned-responses?ordering=${dir === 'desc' ? '-' : ''}${CANNED_SORTS[sort] ?? sort}`)
  return d && {
    rows: d.results.map((r) => ({ ...r, department: r.department === 'All Departments' ? t('All Departments') : r.department })),
    sort, dir, csrf: '',
  }
}

type DjCanned = { departments: { id: number; name: string }[]; values: { id: number; title: string; response: string; notes: string; enabled: boolean; department: number | null; files: DjFile[] } | null }

export async function cannedForm(id?: number): Promise<CannedForm | undefined> {
  const d = await django<DjCanned>('GET', id ? `/canned-responses/${id}` : '/canned-responses/form')
  const v = d?.values
  return d && {
    depts: d.departments,
    values: v ? { id: v.id, title: v.title, response: v.response, notes: v.notes, isenabled: Number(v.enabled), dept_id: v.department ?? 0, files: kept(v.files) } : null,
  }
}

export async function saveCanned(p: { id?: number; title: string; response: string; notes: string; isenabled: number; dept_id: number; keep: number[] }, files: File[]) {
  const sent = await pictures(p.response)
  const d = await django<DjCanned>(p.id ? 'PATCH' : 'POST', p.id ? `/canned-responses/${p.id}` : '/canned-responses', {
    title: p.title, response: sent.html, notes: p.notes, enabled: !!p.isenabled, department: p.dept_id || null,
    keep_files: p.keep, new_files: [...await upload(files), ...sent.tokens],
  })
  return { ok: true, id: d!.values!.id }
}

export async function cannedAct(action: 'enable' | 'disable' | 'delete', ids: number[]) {
  const d = (await django<{ done: number[]; failed: { detail: string }[] }>('POST', '/canned-responses/bulk', { ids, action }))!
  if (!d.done.length) throw new Error(d.failed[0]?.detail)
  return { ok: true, done: d.done.length, failed: d.failed.length }
}
