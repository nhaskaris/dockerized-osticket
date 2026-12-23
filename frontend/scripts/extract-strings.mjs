// Lists every text passed to t('...') or tn('...') in src/ into public/strings.json (the server translates them).
import { readdirSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'

const files = readdirSync('src').filter((f) => /\.tsx?$/.test(f) && f !== 'i18n.ts')
const re = /\bt\(\s*('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")/g
const keys = new Set()
for (const f of files) {
  for (const m of readFileSync(join('src', f), 'utf8').matchAll(re)) {
    const body = m[1].slice(1, -1)
    keys.add(body.replace(/\\(['"\\])/g, '$1'))
  }
}
// tn('one', 'many', n): the singular is the key
const plural = /\btn\(\s*('(?:[^'\\]|\\.)*')/g
for (const f of files) {
  for (const m of readFileSync(join('src', f), 'utf8').matchAll(plural)) keys.add(m[1].slice(1, -1).replace(/\\(['"\\])/g, '$1'))
}
mkdirSync('public', { recursive: true })
writeFileSync('public/strings.json', JSON.stringify([...keys].sort(), null, 1) + '\n')
console.log(`strings.json: ${keys.size} texts`)
