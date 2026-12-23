import { useEffect, useState } from 'react'
import RichEditor from './RichEditor'
import { api } from './manageData'
import { t } from './i18n'

type Item = { key: string; label: string; source: string; rich: boolean; values: Record<string, string> }
type Data = { languages: string[]; items: Item[] }

const languageName = (code: string) => {
  const tag = code.replace('_', '-')
  try { return new Intl.DisplayNames([tag], { type: 'language' }).of(tag) ?? code } catch { return code }
}
const LABELS: Record<string, () => string> = {
  Name: () => t('Name'), Title: () => t('Title'), Instructions: () => t('Instructions'), Label: () => t('Label'),
  'Help Text': () => t('Help Text'), Item: () => t('Item'), 'Page Body': () => t('Page Body'),
}

/** The translations of a help topic, form, list or page, saved on their own next to the record. */
export default function Translations({ kind, id }: { kind: string; id: number }) {
  const [data, setData] = useState<Data | null>(null)
  const [lang, setLang] = useState('')
  const [changed, setChanged] = useState<Record<string, Record<string, string>>>({})
  const [version, setVersion] = useState(0)
  const [state, setState] = useState<{ busy?: boolean; note?: string; error?: string }>({})
  const path = `/content-translations/${kind}/${id}`
  const show = (d: Data) => { setData(d); setLang((l) => l || d.languages[0] || ''); setChanged({}); setVersion((n) => n + 1) }
  const failed = (e: unknown) => setState({ error: e instanceof Error ? e.message : t('Something went wrong') })
  useEffect(() => { api<Data>('GET', path).then(show).catch(failed) }, [path])
  const set = (key: string, text: string) => { setState({}); setChanged((c) => ({ ...c, [key]: { ...c[key], [lang]: text } })) }
  const save = () => {
    setState({ busy: true })
    api<Data>('PUT', path, { values: changed }).then((d) => { show(d); setState({ note: t('Translations saved') }) }).catch(failed)
  }
  return (
    <section className="translations">
      <h3 className="fgroup">{t('Translations')}</h3>
      {state.error && <p className="error" role="alert">{state.error}</p>}
      {data && !data.languages.length && <p className="muted">{t('To translate these texts, add a secondary language under Settings > System.')}</p>}
      {data && !!data.languages.length && !data.items.length && <p className="muted">{t('Nothing to translate yet')}</p>}
      {data && data.languages.length > 1 && (
        <div className="row" role="tablist" aria-label={t('Languages')}>
          {data.languages.map((code) => <button key={code} type="button" role="tab" aria-selected={lang === code} className={'btn' + (lang === code ? ' on' : '')} onClick={() => setLang(code)}>{languageName(code)}</button>)}
        </div>
      )}
      {data && lang && data.items.map((item) => {
        const value = changed[item.key]?.[lang] ?? item.values[lang] ?? ''
        const label = `${LABELS[item.label]?.() ?? item.label} (${languageName(lang)})`
        if (item.rich) return (
          <div key={`${item.key}-${lang}-${version}`} className="dfield"><span>{label}</span>
            <div className="muted translation-source" dangerouslySetInnerHTML={{ __html: item.source }} />
            <RichEditor initial={value} onChange={(h) => set(item.key, h)} placeholder={label} label={label} />
          </div>)
        return (
          <label key={item.key} className="dfield"><span>{label}</span>
            <input type="text" value={value} placeholder={item.source} onChange={(e) => set(item.key, e.target.value)} />
            <small className="muted">{item.source}</small>
          </label>)
      })}
      {data && !!data.items.length && !!data.languages.length && (
        <div className="row">
          <button type="button" className="btn" disabled={state.busy || !Object.keys(changed).length} onClick={save}>{t('Save translations')}</button>
          {state.note && <span role="status" className="muted">{state.note}</span>}
        </div>
      )}
    </section>
  )
}
