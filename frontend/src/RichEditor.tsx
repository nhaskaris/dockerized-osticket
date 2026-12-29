import { useRef, useState } from 'react'
import { t } from './i18n'

// A rich-text box with the classic editor's tools. The browser does the editing; the server cleans
// the HTML with osTicket's own sanitiser before it is stored.
// osTicket's sanitiser cuts a font list at the first space, so only one-word family names are used
const fonts = () => [
  { label: t('Sans Serif'), value: 'Arial, sans-serif' },
  { label: t('Serif'), value: 'Georgia, serif' },
  { label: t('Monospace'), value: 'Courier, monospace' },
]
const blocks = () => [
  { label: t('Normal'), value: 'p' },
  { label: t('Heading 1'), value: 'h1' },
  { label: t('Heading 2'), value: 'h2' },
  { label: t('Heading 3'), value: 'h3' },
  { label: t('Quote'), value: 'blockquote' },
  { label: t('Preformatted'), value: 'pre' },
]
const sizes = () => [
  { label: t('Small'), value: '2' },
  { label: t('Normal'), value: '3' },
  { label: t('Large'), value: '5' },
  { label: t('Huge'), value: '6' },
]

export default function RichEditor({ initial, onChange, placeholder, disabled, label }: {
  initial: string
  onChange: (html: string) => void
  placeholder: string
  disabled?: boolean
  label: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const saved = useRef<Range | null>(null)
  const [source, setSource] = useState(false)
  const [html, setHtml] = useState('')

  const publish = () => onChange(box.current?.innerHTML ?? '')
  // dropdowns and colour pickers take the focus away: remember the selection and put it back
  const remember = () => {
    const sel = window.getSelection()
    if (sel && sel.rangeCount && box.current?.contains(sel.anchorNode)) saved.current = sel.getRangeAt(0).cloneRange()
  }
  const restore = () => {
    box.current?.focus()
    const sel = window.getSelection()
    if (sel && saved.current) { sel.removeAllRanges(); sel.addRange(saved.current) }
  }
  const run = (cmd: string, arg?: string, css = false) => {
    restore()
    document.execCommand('styleWithCSS', false, css ? 'true' : 'false')
    document.execCommand(cmd, false, arg)
    remember()
    publish()
  }
  const link = () => {
    remember()
    const url = prompt(t('Link address (https://…)'))
    if (url && /^(https?:|mailto:)/i.test(url)) run('createLink', url)
  }
  const image = (file?: File) => {
    if (!file || !file.type.startsWith('image/')) return
    const r = new FileReader()
    r.onload = () => run('insertImage', String(r.result))
    r.readAsDataURL(file)
  }
  const toggleSource = () => {
    if (!source) setHtml(box.current?.innerHTML ?? '')
    else if (box.current) { box.current.innerHTML = html; publish() }
    setSource(!source)
  }

  const btn = (title: string, content: React.ReactNode, onClick: () => void, cls = '') => (
    <button type="button" className={cls} title={title} aria-label={title} disabled={disabled || (source && !cls.startsWith('src'))}
      onMouseDown={(e) => e.preventDefault()} onClick={onClick}>{content}</button>
  )
  const pick = (title: string, value: string, items: { label: string; value: string }[], onPick: (v: string) => void) => (
    <select aria-label={title} title={title} value="" disabled={disabled || source} onMouseDown={remember} onChange={(e) => { if (e.target.value) onPick(e.target.value); e.target.value = '' }}>
      <option value="">{value}</option>
      {items.map((x) => <option key={x.value} value={x.value}>{x.label}</option>)}
    </select>
  )

  return (
    <div className="rich">
      <div className="rich-bar" role="toolbar" aria-label={t('Formatting')}>
        {pick(t('Text style'), t('Normal'), blocks(), (v) => run('formatBlock', v))}
        {pick(t('Font'), t('Sans Serif'), fonts(), (v) => run('fontName', v, true))}
        {pick(t('Size'), t('Normal'), sizes(), (v) => run('fontSize', v, true))}
        <span className="sep" />
        {btn(t('Bold'), <b>B</b>, () => run('bold'))}
        {btn(t('Italic'), <i>I</i>, () => run('italic'))}
        {btn(t('Underline'), <u>U</u>, () => run('underline'))}
        {btn(t('Strikethrough'), <s>S</s>, () => run('strikeThrough'))}
        <span className="sep" />
        <label className="color" title={t('Text color')}>
          <span className="a">A</span>
          <input type="color" disabled={disabled || source} defaultValue="#d93025" onMouseDown={remember} onChange={(e) => run('foreColor', e.target.value, true)} aria-label={t('Text color')} />
        </label>
        <label className="color" title={t('Highlight')}>
          <span className="a hl">A</span>
          <input type="color" disabled={disabled || source} defaultValue="#fff176" onMouseDown={remember} onChange={(e) => run('hiliteColor', e.target.value, true)} aria-label={t('Highlight')} />
        </label>
        <span className="sep" />
        {btn(t('Numbered list'), '1.', () => run('insertOrderedList'))}
        {btn(t('Bulleted list'), '•', () => run('insertUnorderedList'))}
        {btn(t('Decrease indent'), '⇤', () => run('outdent'))}
        {btn(t('Increase indent'), '⇥', () => run('indent'))}
        <span className="sep" />
        {btn(t('Quote'), '❝', () => run('formatBlock', 'blockquote'))}
        {btn(t('Code'), '</>', () => run('formatBlock', 'pre'))}
        {btn(t('Horizontal line'), '―', () => run('insertHorizontalRule'))}
        <span className="sep" />
        {btn(t('Link'), '🔗', link)}
        {btn(t('Remove link'), '⛓', () => run('unlink'))}
        {btn(t('Insert image'), '🖼', () => { remember(); picker.current?.click() })}
        <input ref={picker} type="file" accept="image/*" hidden onChange={(e) => { image(e.target.files?.[0]); e.target.value = '' }} />
        <span className="sep" />
        {btn(t('Undo'), '↶', () => run('undo'))}
        {btn(t('Redo'), '↷', () => run('redo'))}
        {btn(t('Clear formatting'), <span>T<sub>x</sub></span>, () => run('removeFormat'))}
        <span className="spacer" />
        {btn(t('HTML source'), 'HTML', toggleSource, 'src' + (source ? ' on' : ''))}
      </div>
      {source && <textarea className="rich-src" value={html} onChange={(e) => setHtml(e.target.value)} spellCheck={false} aria-label={t('HTML source')} />}
      <div
        ref={(el) => { box.current = el; if (el && !el.dataset.ready) { el.innerHTML = initial; el.dataset.ready = '1' } }}
        className="rich-box"
        hidden={source}
        contentEditable={!disabled}
        suppressContentEditableWarning
        role="textbox"
        aria-multiline="true"
        aria-label={label}
        data-placeholder={placeholder}
        onInput={publish}
        onKeyUp={remember}
        onMouseUp={remember}
        onBlur={remember}
        onPaste={(e) => {
          // an image on the clipboard goes in as an image; anything else as plain text (no markup from other pages)
          e.preventDefault()
          const img = Array.from(e.clipboardData.files).find((f) => f.type.startsWith('image/'))
          if (img) image(img)
          else document.execCommand('insertText', false, e.clipboardData.getData('text/plain'))
        }}
      />
    </div>
  )
}
