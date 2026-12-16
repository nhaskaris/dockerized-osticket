// The backend returns message HTML as osTicket stored it. Until the server sanitises it (docs/rest-api.md), this
// keeps only plain formatting: everything else is dropped, text is kept, links need http(s) or mailto.
const TAGS = new Set(['P', 'BR', 'B', 'STRONG', 'I', 'EM', 'U', 'S', 'UL', 'OL', 'LI', 'BLOCKQUOTE', 'PRE', 'CODE', 'A', 'SPAN', 'DIV', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'TABLE', 'THEAD', 'TBODY', 'TR', 'TD', 'TH', 'HR'])
const DROP_WITH_CONTENT = new Set(['SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'SVG', 'MATH', 'TEMPLATE', 'NOSCRIPT', 'HEAD', 'TITLE', 'LINK', 'META', 'FORM'])

function clean(node: Node, into: HTMLElement) {
  for (const child of Array.from(node.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) { into.append(document.createTextNode(child.textContent ?? '')); continue }
    if (child.nodeType !== Node.ELEMENT_NODE) continue
    const el = child as HTMLElement
    if (DROP_WITH_CONTENT.has(el.tagName.toUpperCase())) continue
    if (!TAGS.has(el.tagName)) { clean(el, into); continue } // unknown tag: keep its text, lose the tag
    const copy = document.createElement(el.tagName)
    if (el.tagName === 'A') {
      const href = el.getAttribute('href') ?? ''
      if (/^(https?:|mailto:)/i.test(href.trim())) { copy.setAttribute('href', href.trim()); copy.setAttribute('rel', 'noopener noreferrer nofollow'); copy.setAttribute('target', '_blank') }
    }
    clean(el, copy)
    into.append(copy)
  }
}

export function safeHtml(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html') // an inert document: nothing in it runs
  const out = document.createElement('div')
  clean(doc.body, out)
  return out.innerHTML
}
