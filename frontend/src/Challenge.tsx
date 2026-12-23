import { useCallback, useEffect, useRef, useState } from 'react'
import { djangoChallenges } from './django'

export type Scope = 'agent' | 'user' | 'guest_ticket' | 'register' | 'reset' | 'status'
export type ChallengeInfo = { type: string; site_key: string; scopes: string[]; script: string; theme: string }

type Widget = { render: (el: HTMLElement, options: Record<string, unknown>) => unknown; reset: (id: unknown) => void }
const GLOBALS: Record<string, string> = { turnstile: 'turnstile', recaptcha: 'grecaptcha' }

function load(info: ChallengeInfo): Promise<Widget> {
  const name = GLOBALS[info.type]
  if (!name) return Promise.reject(new Error(info.type))
  const ready = () => {
    const api = (window as unknown as Record<string, Widget | undefined>)[name]
    return api?.render ? api : null
  }
  if (!ready() && !document.querySelector(`script[data-challenge="${info.type}"]`)) {
    const script = document.createElement('script')
    script.src = `${info.script}?render=explicit`
    script.async = true
    script.dataset.challenge = info.type
    script.onerror = () => script.remove()
    document.head.append(script)
  }
  return new Promise((resolve, reject) => {
    let tries = 0
    const wait = setInterval(() => {
      const api = ready()
      if (!api && ++tries < 200) return
      clearInterval(wait)
      if (api) resolve(api)
      else reject(new Error('timeout'))
    }, 50)
  })
}

/** The bot check a plugin asks for on this form: put `widget` in the form, send `token()`, `reset()` after a refusal. */
export function useChallenge(scope: Scope) {
  const [info, setInfo] = useState<ChallengeInfo | null>(null)
  const [box, setBox] = useState<HTMLDivElement | null>(null)
  const token = useRef('')
  const drawn = useRef<{ api: Widget; id: unknown } | null>(null)

  useEffect(() => {
    let live = true
    void djangoChallenges().then((all) => { if (live) setInfo(all.find((c) => c.scopes.includes(scope)) ?? null) })
    return () => { live = false }
  }, [scope])

  useEffect(() => {
    if (!info || !box) return
    let live = true
    const host = document.createElement('div')
    box.append(host)
    void load(info).then((api) => {
      if (!live) return
      const id = api.render(host, {
        sitekey: info.site_key, theme: info.theme,
        callback: (value: string) => { token.current = value },
        'expired-callback': () => { token.current = '' },
      })
      drawn.current = { api, id }
    }).catch(() => undefined)
    return () => { live = false; token.current = ''; drawn.current = null; host.remove() }
  }, [info, box])

  const reset = useCallback(() => {
    token.current = ''
    if (drawn.current) drawn.current.api.reset(drawn.current.id)
  }, [])

  return {
    widget: info ? <div ref={setBox} className="signin-challenge" /> : null,
    token: useCallback(() => token.current, []),
    reset,
  }
}
