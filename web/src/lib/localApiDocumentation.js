import { Marked } from 'marked'
import { stdlibApiDocumentation } from './localApiDocumentationStdlib.js'
import { webApiDocumentation } from './localApiDocumentationWeb.js'

const markdown = new Marked({ gfm: true, async: false })
const collapseWhitespace = value => value.replace(/\s+/g, ' ').trim()
const qualifiedName = /^(?:[\w$]+(?:::|\.))+[\w$]+$/
const languageFamily = new Map([
  ['javascript', 'web'], ['typescript', 'web'], ['javascriptreact', 'web'], ['typescriptreact', 'web'],
])

const catalogs = new Map(Object.entries({ ...stdlibApiDocumentation, web: webApiDocumentation }).map(([language, entries]) => {
  const byName = new Map()
  for (const { original, symbol, summary, url } of entries) {
    const name = symbol.split(/\.|::/).at(-1)
    if (!byName.has(name)) byName.set(name, new Map())
    byName.get(name).set(collapseWhitespace(original), { symbol, summary, url })
  }
  return [language, byName]
}))

function inlineText(tokens) {
  let value = ''
  for (const token of tokens) {
    if (token.type === 'html' || token.type === 'image') return null
    const text = token.tokens ? inlineText(token.tokens) : token.type === 'br' ? ' ' : token.text
    if (typeof text !== 'string') return null
    value += text
  }
  return value
}

function firstProse(sections) {
  for (const { kind, value } of sections) {
    if (kind === 'code') continue
    // The lead paragraph of a long receipt is optional for this lookup.
    // Leave unusually large sections to the existing document reader.
    if (value.length > 65536) return ''
    const plaintext = kind === 'plaintext'
    const blocks = plaintext ? value.split(/\r?\n(?:[ \t]*\r?\n)+/) : markdown.lexer(value)
    for (const block of blocks) {
      if (!plaintext && block.type !== 'paragraph') continue
      const paragraph = plaintext ? block : inlineText(block.tokens)
      if (paragraph === null) return ''
      const text = collapseWhitespace(paragraph)
      if (text && !qualifiedName.test(text)) return text
    }
  }
  return ''
}

// Translate a known lead paragraph from the current language-service receipt.
// An identifier by itself cannot select an entry, nor can a later example.
export function findLocalApiDocumentation({ language, name, sections }) {
  const candidates = catalogs.get(languageFamily.get(language) || language)?.get(name)
  if (!candidates?.size || !sections?.length) return null
  return candidates.get(firstProse(sections)) || null
}
