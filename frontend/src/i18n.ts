import { enabled } from './django'
// Translations come from osTicket: every text passed to t() is listed in strings.json at build time
// (scripts/extract-strings.mjs), and the server returns each one in the agent's language (r=strings).
// A text with %s or %1$s placeholders is filled in by t() itself.
let dict: Record<string, string> = {}

// the sign-in screens run before anyone is signed in, so their texts come from the public endpoint
export const onSignIn = () => /^#\/(login|reset)(\/|$)/.test(location.hash)

// the support portal (client.html) is for customers and has its own endpoint
const portal = () => typeof window !== 'undefined' && !!(window as unknown as { OST?: unknown }).OST

export async function loadStrings(): Promise<void> {
  if (!portal() && enabled()) {
    try { // the Django backend answers the same for staff and for the sign-in screens
      const res = await fetch('/api/v1/translations', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      if (res.ok) { dict = ((await res.json()) as { strings: Record<string, string> }).strings; return }
    } catch { /* the PHP route below */ }
  }
  if (portal() && localStorage.getItem('ost.api') !== 'php') {
    try {
      const res = await fetch('/api/v1/portal/translations', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      if (res.ok) { dict = ((await res.json()) as { strings: Record<string, string> }).strings; return }
    } catch { /* the PHP route below */ }
  }
  try {
    const res = await fetch(portal() ? ((window as unknown as { OST: { root: string } }).OST.root || '/') + 'client-api.php?r=strings' : onSignIn() ? '/scp/signin-api.php?r=strings' : '/scp/app-api.php?r=strings', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    if (res.ok) dict = ((await res.json()) as { strings: Record<string, string> }).strings
  } catch {
    // no translations: the English texts are used
  }
}

export function t(text: string, ...args: (string | number)[]): string {
  let out = dict[text] || text
  let next = 0
  out = out.replace(/%(?:(\d+)\$)?[sd]/g, (_m, n?: string) => String(args[n ? Number(n) - 1 : next++] ?? ''))
  return out
}
