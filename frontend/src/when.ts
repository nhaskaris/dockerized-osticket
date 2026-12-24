// Dates from /api/v1 are moments (ISO, UTC); they are shown and typed in the agent's time zone.
import { locale } from './i18n'

let zone: string | undefined

export function setZone(z: string) {
  try { new Intl.DateTimeFormat(undefined, { timeZone: z }); zone = z } catch { zone = undefined }
}

// Admin Panel > Settings > Date and Time Format: the reader's own, a forced 24-hour clock, or ICU patterns
export type DateFormats = { mode: string; date?: string; time?: string; datetime?: string }
let formats: DateFormats = { mode: '' }
export function setFormats(f: DateFormats | undefined) { formats = f ?? { mode: '' } }

function custom(at: Date, pattern: string): string {
  const part = (options: Intl.DateTimeFormatOptions, type: string, lang = locale()) =>
    new Intl.DateTimeFormat(lang, { ...options, timeZone: zone }).formatToParts(at).find((p) => p.type === type)?.value ?? ''
  const n = Object.fromEntries(new Intl.DateTimeFormat('en-GB', {
    year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric', hourCycle: 'h23', timeZone: zone,
  }).formatToParts(at).map((p) => [p.type, Number(p.value)]))
  const pad = (value: number, width: number) => String(value).padStart(width, '0')
  const width = (length: number) => (length >= 4 ? 'long' : 'short')
  return pattern.replace(/''|'((?:[^']|'')*)'|([a-zA-Z])\2*/g, (token, quoted: string | undefined, letter: string | undefined) => {
    if (quoted !== undefined) return quoted.replace(/''/g, "'")
    if (!letter) return "'"
    const length = token.length
    switch (letter) {
      case 'y': return length === 2 ? pad(n.year % 100, 2) : pad(n.year, length)
      case 'M': case 'L':
        if (length < 3) return pad(n.month, length)
        return letter === 'M' ? part({ month: width(length), day: 'numeric' }, 'month') : part({ month: width(length) }, 'month')
      case 'd': return pad(n.day, length)
      case 'E': return part({ weekday: width(length) }, 'weekday')
      case 'a': return part({ hour: 'numeric', hour12: true }, 'dayPeriod')
      case 'H': return pad(n.hour, length)
      case 'h': return pad(n.hour % 12 || 12, length)
      case 'K': return pad(n.hour % 12, length)
      case 'k': return pad(n.hour || 24, length)
      case 'm': return pad(n.minute, length)
      case 's': return pad(n.second, length)
      case 'z': return part({ timeZoneName: width(length) }, 'timeZoneName')
      default: return ''
    }
  })
}

// a moment as the help desk writes it; `style` is how the reader's own language writes it
export function written(at: Date, kind: 'date' | 'datetime', style: Intl.DateTimeFormatOptions): string {
  const pattern = formats.mode === 'custom' ? formats[kind] : ''
  if (pattern) return custom(at, pattern)
  const clock: Intl.DateTimeFormatOptions = formats.mode === '24' && kind === 'datetime' ? { hourCycle: 'h23' } : {}
  return new Intl.DateTimeFormat(locale(), { ...style, ...clock, timeZone: zone }).format(at)
}

export function when(iso: string | null | undefined): string {
  if (!iso) return ''
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return iso
  return written(at, 'datetime', { dateStyle: 'short', timeStyle: 'short' })
}

// "YYYY-MM-DD HH:MM" on the agent's clock
export function wall(at: Date): string {
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-GB', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: zone,
  }).formatToParts(at).map((x) => [x.type, x.value]))
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`
}

// the moment that is `local` ("YYYY-MM-DD HH:MM") on the agent's clock
export function moment(local: string): Date {
  const guess = new Date(local.replace(' ', 'T') + 'Z')
  const offset = (at: Date) => new Date(wall(at).replace(' ', 'T') + 'Z').getTime() - at.getTime()
  const first = new Date(guess.getTime() - offset(guess))
  return new Date(guess.getTime() - offset(first))
}
