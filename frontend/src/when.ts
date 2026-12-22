// Dates from /api/v1 are moments (ISO, UTC); they are shown and typed in the agent's time zone.
let zone: string | undefined
let locale: string | undefined

export function setZone(z: string, lang?: string) {
  try { new Intl.DateTimeFormat(undefined, { timeZone: z }); zone = z } catch { zone = undefined }
  locale = lang?.replace('_', '-')
}

export function when(iso: string | null | undefined): string {
  if (!iso) return ''
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return iso
  return new Intl.DateTimeFormat(locale || undefined, { dateStyle: 'short', timeStyle: 'short', timeZone: zone }).format(at)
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
