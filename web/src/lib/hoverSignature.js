// Conservative facts from the *leading* language-server declaration. These are
// display annotations, never a parser for project code or inferred behavior.
import { Marked } from 'marked'

const parser = new Marked({ gfm: true, async: false })
const aliases = { py: 'python', ts: 'typescript', js: 'javascript', tsx: 'typescript', jsx: 'javascript', typescriptreact: 'typescript', javascriptreact: 'javascript', 'c++': 'cpp', 'c#': 'csharp', cs: 'csharp', kt: 'kotlin', rs: 'rust' }
const languageOf = language => aliases[String(language).toLowerCase()] || String(language).toLowerCase()
const names = '[\\p{L}_$][\\p{L}\\p{N}_$]*(?:[.:]{1,2}[\\p{L}_$][\\p{L}\\p{N}_$]*)*'

function textOf(tokens) {
  return (tokens || []).map(token => token.tokens ? textOf(token.tokens)
    : ['html', 'image', 'code'].includes(token.type) ? '' : typeof token.text === 'string' ? token.text : token.type === 'br' ? ' ' : '').join('')
}

// All positions use UTF-16, matching Monaco/LSP. A Rust lifetime is not a quote.
function walk(value, visit, language) {
  const stack = [], pairs = { ')': '(', ']': '[', '>': '<', '}': '{' }
  let quote = ''
  for (let index = 0; index < value.length; index++) {
    const character = value[index]
    if (quote) {
      if (character === '\\') index++
      else if (character === quote) quote = ''
      continue
    }
    if (character === '"' || character === '`' || character === "'" && !(language === 'rust' && /^'[\p{L}_]/u.test(value.slice(index)))) { quote = character; continue }
    if (visit?.(character, index, stack) === false) return index
    if ('([{'.includes(character) || character === '<' && value[index + 1] !== '=') stack.push(character)
    else if (Object.hasOwn(pairs, character) && !(character === '>' && ['=', '-'].includes(value[index - 1]))) {
      if (stack.pop() !== pairs[character]) return -1
    }
  }
  return stack.length || quote ? -1 : value.length
}

function split(value, separator, language) {
  const rows = [], valid = walk(value, (character, index, stack) => {
    if (character === separator && !stack.length) rows.push(index)
  }, language)
  if (valid < 0) return null
  let cursor = 0
  return [...rows, value.length].map(index => { const item = value.slice(cursor, index).trim(); cursor = index + 1; return item })
}

function withoutDefault(value, language) {
  const index = walk(value, (character, index, stack) => character === '=' && value[index + 1] !== '>' && !stack.length ? false : undefined, language)
  return index < 0 ? '' : value.slice(0, index).trim()
}

function explicitType(value, language) {
  let type = value.trim()
  if (!type || type.length > 512 || /[\r\n;{}=]/.test(type.replace(/=>/g, ''))
    || !/^[\p{L}\p{N}_$.,:<>()\[\]&*|?!'" +\-]+$/u.test(type.replace(/=>/g, '')) || walk(type, null, language) < 0) return ''
  // Natural prose is not an annotation. C-family qualifiers and Rust borrows
  // are explicit type syntax; named Go returns remain deliberately unparsed.
  let check = type.replace(/\b(?:const|volatile|signed|unsigned|long|short|struct|enum|class)\s+/g, '')
  if (language === 'rust') check = check.replace(/&\s*(?:'[\p{L}_][\p{L}\p{N}_]*\s*)?(?:mut\s+)?/gu, '&')
  if (/[\p{L}\p{N}_$]\s+[\p{L}_$]/u.test(check) || /^(?:return|throw|new|this|This)\b/.test(check)) return ''
  return type
}

function parameters(value, language) {
  const rows = split(value, ',', language)
  if (!rows || rows.length > 100) return undefined
  const result = []
  for (const row of rows) {
    if (!row || row === 'void' || row === '/' || row === '*') continue
    const source = withoutDefault(row, language)
    if (!source) return undefined
    let match, name = '', type = ''
    if (['c', 'cpp', 'csharp', 'php', 'go'].includes(language)) {
      if (language === 'php') match = /^(.+?)\s+([&.]?\$[\p{L}_][\p{L}\p{N}_]*)$/u.exec(source)
      else match = /^(.+?[\s*&])([\p{L}_$][\p{L}\p{N}_$]*)$/u.exec(source)
      if (language === 'go') {
        match = /^([\p{L}_][\p{L}\p{N}_]*)\s+(.+)$/u.exec(source)
        if (match) { name = match[1]; type = explicitType(match[2].replace(/^\.\.\./, '[]'), language) }
      } else if (match) {
        name = match[2].replace(/^[&.]/, ''); type = explicitType(match[1].replace(/^(?:ref|out|in|params|this)\s+/, ''), language)
      }
      if (match && !type) return undefined
    } else {
      match = /^((?:\.\.\.|\*\*?|&(?:mut\s+)?)?[\p{L}_$][\p{L}\p{N}_$]*\??)\s*:\s*(.+)$/u.exec(source)
      if (language === 'swift' && !match) match = /^(?:_|[\p{L}_][\p{L}\p{N}_]*)\s+([\p{L}_][\p{L}\p{N}_]*)\s*:\s*(.+)$/u.exec(source)
      if (match) { name = match[1]; type = explicitType(match[2], language); if (!type) return undefined }
    }
    if (!name && ['python', 'typescript', 'javascript', 'lua'].includes(language)
      && /^(?:\.\.\.|\*\*?)?[\p{L}_$][\p{L}\p{N}_$]*$/u.test(source)) name = source
    if (!name && language === 'php' && /^\$[\p{L}_][\p{L}\p{N}_]*$/u.test(source)) name = source
    if (!name && language === 'rust' && source === 'self') name = source
    if (language === 'rust' && /^&(?:'\w+\s+)?(?:mut\s+)?self$/.test(source)) name = source
    if (!name) return undefined
    result.push({ name, ...(type ? { type } : {}) })
  }
  return result
}

function functionFacts(body, language, label) {
  let head, category = label || 'function', returnType = ''
  if (language === 'python') head = new RegExp(`^(?:async\\s+)?def\\s+${names}\\s*\\(`, 'u').exec(body)
  if (['typescript', 'javascript'].includes(language)) head = new RegExp(`^(?:(?:export|declare|default|async)\\s+)*function(?:\\s*\\*)?\\s+${names}(?:<[^<>()]*>)?\\s*\\(`, 'u').exec(body)
  if (language === 'rust') head = new RegExp(`^(?:pub(?:\\([^)]*\\))?\\s+)?(?:(?:async|unsafe|const|extern)\\s+)*fn\\s+${names}(?:<[^<>()]*>)?\\s*\\(`, 'u').exec(body)
  if (language === 'go') {
    head = new RegExp(`^func\\s+(?:\\([^)]*\\)\\s*)?${names}(?:\\[[^\\]]*\\])?\\s*\\(`, 'u').exec(body)
    if (head && /^func\s+\(/.test(body)) category = 'method'
  }
  if (language === 'php') head = new RegExp(`^(?:(?:public|protected|private|static|final|abstract)\\s+)*function\\s*&?\\s*${names}\\s*\\(`, 'u').exec(body)
  if (language === 'kotlin') head = new RegExp(`^(?:(?:public|private|protected|internal|override|open|suspend|inline|tailrec|operator|infix)\\s+)*fun\\s+(?:<[^<>()]*>\\s*)?${names}\\s*\\(`, 'u').exec(body)
  if (language === 'swift') head = new RegExp(`^(?:(?:public|private|internal|fileprivate|open|static|class|override|mutating|nonmutating)\\s+)*func\\s+${names}(?:<[^<>()]*>)?\\s*\\(`, 'u').exec(body)
  if (language === 'lua') head = new RegExp(`^(?:local\\s+)?function\\s+${names}\\s*\\(`, 'u').exec(body)
  if (!head && ['function', 'method'].includes(label)) head = new RegExp(`^${names}(?:<[^<>()]*>)?\\s*\\(`, 'u').exec(body)
  if (!head && ['c', 'cpp', 'csharp'].includes(language)) {
    const match = new RegExp(`^(.+?[\\s*&])(${names})(?:<[^<>()]*>)?\\s*\\(`, 'u').exec(body)
    if (match) {
      const type = match[1].replace(/^(?:(?:public|private|protected|internal|static|abstract|virtual|override|async|extern|inline|constexpr|friend|sealed|new|unsafe|partial)\s+)+/, '')
      returnType = explicitType(type, language)
      if (returnType) {
        head = match
        if (language === 'csharp' && match[2].includes('.')) category = 'method'
      }
    }
  }
  if (!head || label && !['function', 'method'].includes(label)) return null
  const start = head[0].lastIndexOf('(')
  let depth = 0, close = -1, quote = ''
  for (let index = start; index < body.length; index++) {
    const character = body[index]
    if (quote) { if (character === '\\') index++; else if (character === quote) quote = '' }
    else if (character === '"' || character === '`' || character === "'" && language !== 'rust') quote = character
    else if (character === '(') depth++
    else if (character === ')' && --depth === 0) { close = index; break }
  }
  if (close < 0) return null
  const tail = body.slice(close + 1).trim()
  const annotation = ['python', 'rust', 'swift'].includes(language) ? /^(?:async\s+)?(?:throws\s+)?->\s*(.+?)\s*[:;]?$/.exec(tail)
    : ['typescript', 'javascript', 'php', 'kotlin'].includes(language) ? /^:\s*(.+?)\s*;?$/.exec(tail)
      : language === 'go' && tail ? [tail, tail] : null
  if (annotation) returnType = explicitType(annotation[1], language)
  const args = parameters(body.slice(start + 1, close), language)
  return { category, ...(returnType ? { returnType } : {}), ...(args ? { parameters: args } : {}) }
}

function valueFacts(body, language, label) {
  let category = label, type = '', match
  if (['typescript', 'javascript', 'python', 'rust', 'kotlin', 'swift'].includes(language)) {
    match = /^(?:(?:export|declare|pub|public|private|protected|internal|static|readonly)\s+)*(?:(const|let|var|val)(?:\s+mut)?\s+)?([\p{L}_$][\p{L}\p{N}_$]*\??)\s*:\s*(.+?)\s*;?$/u.exec(body)
    if (match) { category ||= 'variable'; type = explicitType(withoutDefault(match[3], language), language) }
  }
  if (language === 'go') {
    match = /^(?:(?:var|const)\s+)?([\p{L}_][\p{L}\p{N}_]*)\s+(.+)$/u.exec(body)
    if (match) { category ||= 'variable'; type = explicitType(withoutDefault(match[2], language), language) }
  }
  if (['c', 'cpp', 'csharp', 'php'].includes(language)) {
    match = new RegExp(`^(.+?[\\s*&])(\\$?${names})\\s*;?$`, 'u').exec(body)
    if (match) {
      type = explicitType(withoutDefault(match[1].replace(/^(?:(?:public|private|protected|internal|static|readonly|extern)\s+)+/, ''), language), language)
      category ||= 'variable'
    }
  }
  if (type && ['variable', 'parameter', 'property'].includes(category)) return { category, type }
  if (label === 'class' && new RegExp(`^${names}(?:<[^<>()]*>|\\[[^\\[\\]()]*\\])?$`, 'u').test(body)) return { category: label }
  return {}
}

function declaredCategory(body, language) {
  const supported = ['python', 'typescript', 'javascript', 'rust', 'go', 'c', 'cpp', 'csharp', 'php', 'kotlin', 'swift', 'lua']
  if (!supported.includes(language)) return null
  const go = language === 'go' && /^type\s+[\p{L}_][\p{L}\p{N}_]*(?:\[[^\]]*\])?\s+(struct|interface)\b/u.exec(body)
  if (go) return { category: go[1] }
  const match = /^(?:(?:export|declare|default|public|private|protected|internal|abstract|open|sealed|pub|final|partial)\s+)*(class|interface|struct|enum|namespace)\s+([\p{L}_$][\p{L}\p{N}_$]*)(?=[\s:<{(;]|$)/u.exec(body)
  if (match && !(language === 'python' && match[1] !== 'class')) return { category: match[1] }
  return null
}

export function serverSignatureFacts(contents, modelLanguage) {
  const section = contents.find(item => item.value.trim())
  if (!section) return {}
  const block = section.kind === 'code' ? null : parser.lexer(section.value).find(item => item.type !== 'space')
  const text = (section.kind === 'code' ? section.value : block?.type === 'code' ? block.text
    : block?.type === 'paragraph' ? textOf(block.tokens) : '').trim()
  if (!text || text.length > 8192) return {}
  const language = languageOf(section.language || (block?.type === 'code' ? block.lang?.split(/\s/)[0] : '') || modelLanguage)
  const label = /^\((function|method|class|variable|parameter|property|const|constant)\)\s+/.exec(text)
  // An unlabelled prose paragraph cannot prove a C-style typed declaration.
  // Explicit language keywords remain useful for servers that use Markdown
  // paragraphs for their signatures, but natural language never becomes code.
  if (!label && section.kind !== 'code' && block?.type !== 'code'
    && !/^(?:(?:export|declare|public|private|pub|async|static|local|internal|suspend)\s+)*(?:def|fn|fun|func|function|let|const|var|val)\s+/.test(text)) return {}
  const category = ['const', 'constant'].includes(label?.[1]) ? 'variable' : label?.[1]
  const body = label ? text.slice(label[0].length) : text
  const facts = functionFacts(body, language, category) || declaredCategory(body, language) || valueFacts(body, language, category)
  return Object.keys(facts).length ? { ...facts, text, language,
    ...(language === 'python' && label?.[1] === 'constant' ? { constant: true } : {}) } : {}
}
