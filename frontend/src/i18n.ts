// Translations come from osTicket: every text passed to t() is listed in strings.json at build time
// (scripts/extract-strings.mjs), and the server returns each one in the agent's language (GET /translations).
// A text with %s or %1$s placeholders is filled in by t() itself.
let dict: Record<string, string> = {}
let forms: Record<string, string[]> = {}
let format: string | undefined
let counting = new Intl.PluralRules('en')
const CATEGORIES = ['zero', 'one', 'two', 'few', 'many', 'other'] // gettext lists a language's forms in this order

// how dates and numbers are written; undefined leaves it to the browser
export const locale = () => format

export const num = (n: number, digits = 0) => new Intl.NumberFormat(format, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n)

export const fileSize = (n: number) => (n >= 1048576 ? `${num(n / 1048576, 1)} MB` : `${num(Math.max(1, Math.round(n / 1024)))} KB`)

type Answer = { language: string; locale: string; rtl: boolean; strings: Record<string, string>; plurals: Record<string, string[]> }

function apply(a: Answer) {
  dict = a.strings
  forms = a.plurals
  try { new Intl.DateTimeFormat(a.locale); format = a.locale } catch { format = undefined }
  const language = a.language.replace('_', '-')
  try { counting = new Intl.PluralRules(language) } catch { /* English rules */ }
  const page = document.documentElement
  page.lang = language
  page.dir = a.rtl ? 'rtl' : 'ltr'
  page.classList.toggle('rtl', a.rtl)
}

// the sign-in screens run before anyone is signed in, so their texts come from the public endpoint
export const onSignIn = () => /^#\/(login|reset)(\/|$)/.test(location.hash)

// the support portal (client.html) is for customers and has its own endpoint
const portal = () => typeof window !== 'undefined' && !!(window as unknown as { OST?: unknown }).OST

export async function loadStrings(): Promise<void> {
  try { // the same answer for staff and for the sign-in screens
    const res = await fetch(portal() ? '/api/v1/portal/translations' : '/api/v1/translations', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    if (res.ok) apply((await res.json()) as Answer)
  } catch {
    // no translations: the English texts are used
  }
}

const fill = (text: string, args: (string | number)[]) => {
  let next = 0
  return text.replace(/%(?:(\d+)\$)?[sd]/g, (_m, n?: string) => String(args[n ? Number(n) - 1 : next++] ?? ''))
}

export function t(text: string, ...args: (string | number)[]): string {
  return fill(dict[text] || text, args)
}

// a text with a count: tn('%s file', '%s files', 3); the count is the first placeholder's value unless others are given
export function tn(one: string, many: string, n: number, ...args: (string | number)[]): string {
  const translated = forms[one]
  let text = n === 1 ? one : many
  if (translated) {
    const order = [...counting.resolvedOptions().pluralCategories].sort((a, b) => CATEGORIES.indexOf(a) - CATEGORIES.indexOf(b))
    text = translated[Math.min(order.indexOf(counting.select(n)), translated.length - 1)]
  }
  return fill(text, args.length ? args : [num(n)])
}
