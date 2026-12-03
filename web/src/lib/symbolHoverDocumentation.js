// Shared facts from an LSP hover. Only explicit server signatures, semantic
// tokens and documentation provide evidence; symbol names never imply purpose.
import { Marked } from 'marked'
import { hoverMarkdownStrings, normalizeHoverDocumentation } from './hoverDocumentation.js'
import { serverSignatureFacts as signatureFacts } from './hoverSignature.js'
import { findLocalApiDocumentation } from './localApiDocumentation.js'
import { pythonDeclarationDocumentation, pythonTypeExplanation } from './pythonDeclarationDocumentation.js'
import { documentationHref } from './quickDocumentation.js'

const parser = new Marked({ gfm: true, async: false })
const languages = { python: 'Python', javascript: 'JavaScript', typescript: 'TypeScript', javascriptreact: 'JavaScript JSX', typescriptreact: 'TypeScript TSX', go: 'Go', rust: 'Rust', c: 'C', cpp: 'C++', csharp: 'C#', java: 'Java', vue: 'Vue', ruby: 'Ruby', php: 'PHP', kotlin: 'Kotlin', swift: 'Swift', lua: 'Lua', dart: 'Dart', powershell: 'PowerShell', shell: 'Shell', sql: 'SQL', html: 'HTML', css: 'CSS', scss: 'SCSS', less: 'Less', json: 'JSON', yaml: 'YAML', xml: 'XML' }
const categories = { namespace: '命名空间', type: '类型', class: '类', enum: '枚举', interface: '接口', struct: '结构体', typeParameter: '类型参数', parameter: '参数', variable: '变量', field: '成员变量', property: '属性', enumMember: '枚举常量', event: '事件', function: '函数', method: '方法', macro: '宏', decorator: '装饰器', keyword: '关键字', comment: '注释', string: '字符串', number: '数值', operator: '运算符' }
const modifiers = { declaration: '声明位置', definition: '定义位置', readonly: '只读', static: '静态', deprecated: '已弃用', abstract: '抽象', async: '异步', modification: '修改位置', documentation: '文档', defaultLibrary: '标准库' }
const literal = value => String(value).replace(/&/g, '&amp;').replace(/[\\`*_{}\[\]()#+\-.!<>|~=:]/g, character => `&#${character.codePointAt(0)};`)
const localApiSummarySource = '本地 API 摘要'

function semanticCategoryOf(token) {
  const category = categories[token?.type]
  if (!['variable', 'field', 'property'].includes(token?.type)) return category
  // These modifiers do not establish a language's const semantics or whether a
  // variable is local. Keep the service's distinction between fields/properties.
  const flags = Array.isArray(token.modifiers) ? token.modifiers : []
  const base = flags.includes('static') ? token.type === 'property' ? '静态属性' : '静态变量' : category
  return flags.includes('readonly') ? `只读${base}` : base
}

export function documentationTranslationState(value) {
  if (!value || typeof value !== 'object') return null
  if (value.status === 'pending') return 'pending'
  if (value.status === 'failed') return 'failed'
  if (value.status === 'untranslated') return 'untranslated'
  return value.language === 'zh-CN' && value.source === 'configured-model' && (!value.status || value.status === 'ready') ? 'ready' : null
}

export function documentationTranslationProgress(value) {
  const translated = value?.translated_parts, total = value?.total_parts
  return value?.progressive === true && Number.isSafeInteger(translated) && Number.isSafeInteger(total)
    && total > 0 && translated >= 0 && translated <= total ? { translated, total } : null
}

const translationErrors = {
  provider_unavailable: '请在模型设置中配置可用模型后重试。',
  queue_full: '翻译队列繁忙，请稍后重试。',
  timeout: '翻译超时，请重试。',
  invalid_response: '翻译结果未通过校验，请重试。',
  provider_error: '翻译请求未成功，请重试。',
  input_too_large: '说明内容过长，暂时无法翻译。',
  request_failed: '连接中断，请重试。',
}
export function documentationTranslationPresentation(document, { missing = false } = {}) {
  const metadata = document?.documentation_translation
  const supplied = documentationTranslationState(metadata)
  const localApiSummary = document?.symbol?.purposeSource === localApiSummarySource
  const untranslated = missing || (localApiSummary && document.untranslated === true)
  let status = metadata?.required === false ? null
    : supplied === 'ready' && untranslated ? 'untranslated' : supplied || (untranslated ? 'untranslated' : null)
  const detached = document?.detached && ['pending', 'failed', 'untranslated'].includes(status)
  if (detached) status = 'untranslated'
  const progress = detached ? null : documentationTranslationProgress(metadata)
  const completed = progress && `已翻译 ${progress.translated}/${progress.total} 段`
  const label = ({ untranslated: '未翻译', pending: '翻译中', failed: '翻译失败', ready: '已翻译' })[status] || ''
  const translationSubject = localApiSummary ? '语言服务文档' : '中文说明'
  const message = detached ? '文件已切换或修改，请重新打开该符号的说明以更新翻译。'
    : status === 'pending' ? progress ? `${completed}。其余段落继续翻译，期间显示原文。` : `正在翻译${translationSubject}，完成后自动更新。`
    : status === 'failed' ? `${progress?.translated ? `${completed}。` : ''}${translationErrors[metadata?.error_code] || `${translationSubject}翻译失败，可重试或查看原文。`}`
      : status === 'untranslated' ? localApiSummary ? '语言服务文档尚未翻译。' : '这段说明尚未翻译。' : ''
  return { status, label, message, ...(progress ? { progress } : {}),
    canRetry: !detached && ['untranslated', 'failed'].includes(status) && metadata?.retryable !== false,
    action: status === 'failed' ? '重试翻译' : '翻译为中文' }
}

export function documentationTranslationNote(value, { untranslated = false, purposeSource } = {}) {
  const state = documentationTranslationState(value)
  const presentation = documentationTranslationPresentation({ documentation_translation: value, symbol: { purposeSource } }, { missing: untranslated })
  const text = state === 'ready' && !untranslated ? '**文档中文翻译：** 模型翻译，签名、类型与代码保持原文。'
    : presentation.message ? `**中文说明：** ${presentation.message}` : ''
  return text ? [{ kind: 'markdown', value: text }] : []
}

const hasChinese = value => /\p{Script=Han}/u.test(value)

// Chinese is the default reading view, not a claim that unavailable prose has
// been translated. Keep original server receipts separately for an opt-in view.
// Code examples/signatures are always retained, including English identifiers.
export function chineseDocumentationProjection(serverResult, language = '') {
  const original = normalizeHoverDocumentation(serverResult?.contents)
  let untranslated = false
  const sections = original.flatMap(section => {
    if (section.kind === 'code') return [section]
    if (section.kind === 'plaintext') {
      if (hasChinese(section.value) || !/[a-z]/i.test(section.value)) return [section]
      untranslated = true
      return []
    }
    const signature = signatureFacts([section], language)
    const blocks = parser.lexer(section.value)
    let omitted = false
    const kept = blocks.map(block => {
      const raw = block.raw || ''
      if (block.type === 'space' || block.type === 'code' || hasChinese(raw) || !/[a-z]/i.test(raw)) return raw
      if (signature.text && block.type === 'paragraph' && textOf(block.tokens).trim() === signature.text) return raw
      // These are provenance labels, not prose translations. Preserve literal
      // package/file names while presenting the established labels in Chinese.
      const source = /^(\s*)(Source|Defined in|Since|Author|Version)\s*:\s*/i.exec(raw)
      if (source) {
        const label = { source: '来源', 'defined in': '定义位置', since: '起始版本', author: '作者', version: '版本' }[source[2].toLowerCase()]
        return raw.replace(source[0], `${source[1]}${label}：`)
      }
      omitted = untranslated = true
      return ''
    }).join('').trim()
    if (!omitted && kept === section.value.trim()) return [section]
    return kept ? [{ ...section, value: kept }] : []
  })
  const restored = normalizeHoverDocumentation(serverResult?._code_agent_original?.contents)
  const originalSections = restored.length ? restored : JSON.stringify(sections) !== JSON.stringify(original) ? original : []
  return { sections, originalSections, untranslated }
}

function textOf(tokens) {
  return (tokens || []).map(token => {
    if (['html', 'image', 'code'].includes(token.type)) return ''
    if (token.tokens) return textOf(token.tokens)
    return typeof token.text === 'string' ? token.text : token.type === 'br' ? ' ' : ''
  }).join('')
}

function* proseParagraphs(blocks) {
  for (const block of blocks) {
    if (block.type === 'paragraph') yield block
    else if (block.type === 'blockquote') yield* proseParagraphs(block.tokens)
  }
}

function prose(contents, signature) {
  for (const section of contents) {
    if (section.kind === 'code') continue
    for (const block of proseParagraphs(parser.lexer(section.value))) {
      if (signature.text && textOf(block.tokens).trim() === signature.text) continue
      const lines = textOf(block.tokens).split(/\r\n|\r|\n/).map(line => line.trim()).filter(line => line
        && !/^(?:source|来源|出处|defined in|defined at|since|author|version|see also|parameters?|returns?|参数|返回值?)\s*[:：]/i.test(line)
        && !/^(?:import|package|namespace|class|interface|struct|enum|type|def|async def|fn|pub fn|func|function)\s+/.test(line)
        && !/^[\w.$]+(?:\([^)]*\))?\s*;?$/.test(line))
      const text = lines.join(' ').replace(/\s+/g, ' ').trim()
      if (text) return Array.from(text).slice(0, 360).join('') + (Array.from(text).length > 360 ? '…' : '')
    }
  }
  return ''
}

function wordAt(model, position) {
  const word = model.getWordAtPosition?.(position)
  if (!word || typeof word.word !== 'string' || !word.word || word.word.length > 256
    || !Number.isInteger(word.startColumn) || !Number.isInteger(word.endColumn)
    || !Number.isInteger(position.lineNumber) || position.lineNumber < 1
    || !Number.isInteger(position.column) || position.column < word.startColumn || position.column > word.endColumn) return null
  const line = model.getLineContent?.(position.lineNumber) ?? model.getValue?.().split(/\r\n|\r|\n/)[position.lineNumber - 1]
  return typeof line === 'string' && line.slice(word.startColumn - 1, word.endColumn - 1) === word.word ? word : null
}

export function describeSymbolHover({ model, position, serverResult, semanticToken = null } = {}) {
  if (!model || model.isDisposed?.() || !position) return null
  const original = normalizeHoverDocumentation(serverResult?.contents)
  const language = model.getLanguageId?.() || 'plaintext', word = wordAt(model, position)
  const semanticCategory = word && semanticCategoryOf(semanticToken)
  // A semantic classification is useful even if the server has no prose. Its
  // validated range and the current model's exact word are the only evidence.
  if (!original.length && !semanticCategory) return null
  const signature = signatureFacts(original, language)
  const projection = chineseDocumentationProjection(serverResult, language)
  const readingSections = documentationTranslationProgress(serverResult?.documentation_translation) ? original : projection.sections
  const declaration = language === 'python' ? pythonDeclarationDocumentation({ model, position, word, signature }) : null
  const serverPurpose = prose(projection.sections, signature)
  // Match against the actual documentation receipt so the cached translation
  // of a paragraph cannot change the API identity or its reference link.
  const originalContents = serverResult?._code_agent_original?.contents
  const localApi = findLocalApiDocumentation({
    language, name: word?.word,
    sections: originalContents == null ? original : normalizeHoverDocumentation(originalContents),
  })
  const localPurpose = localApi && !hasChinese(serverPurpose) ? localApi.summary : ''
  const purpose = localPurpose || serverPurpose || declaration?.purpose || ''
  const purposeSource = localPurpose ? localApiSummarySource
    : serverPurpose ? '语言服务器文档' : declaration ? `声明前的代码注释（第 ${declaration.purposeLine} 行）` : ''
  const typeExplanation = language === 'python' && signature.type ? pythonTypeExplanation(signature.type) : ''
  const category = semanticCategory || categories[signature.category]
  const attributes = [...new Set((semanticToken?.modifiers || []).map(name => modifiers[name]).filter(Boolean))]
  if (signature.constant) attributes.push('常量标记（语言服务）')
  const lines = [word ? `**名称：** ${literal(word.word)}` : '', `**语言：** ${literal(languages[language] || language)}`]
  if (category) lines.push(`**类别：** ${category}（${semanticCategory ? '语言服务语义信息' : '语言服务器签名'}）`)
  if (attributes.length) lines.push(`**属性：** ${attributes.join('、')}`)
  if (signature.returnType) lines.push(`**返回类型：** ${literal(signature.returnType)}`)
  if (signature.type) lines.push(`**类型：** ${literal(signature.type)}`)
  if (typeExplanation) lines.push(`**类型说明：** ${literal(typeExplanation)}`)
  if (signature.parameters?.length) lines.push(`**参数：** ${signature.parameters.map(item => literal(item.name + (item.type ? `: ${item.type}` : ''))).join('、')}`)
  if (purpose) lines.push(`**作用：** ${literal(purpose)}`, `作用依据：${purposeSource}。`)
  const apiLink = documentationHref(localApi?.url)
  if (apiLink) lines.push(`[官方 API 文档](<${apiLink}>)`)
  const detail = { kind: 'markdown', value: lines.filter(Boolean).join('\n\n') }
  const sections = [detail, ...documentationTranslationNote(serverResult?.documentation_translation,
    { untranslated: projection.untranslated, purposeSource }),
    ...(projection.originalSections.length ? [{ kind: 'markdown', value: 'Ctrl+Q 查看完整说明或原文。' }] : []), ...readingSections]
  const range = serverResult?.range?.start && serverResult?.range?.end ? {
    startLineNumber: serverResult.range.start.line + 1, startColumn: serverResult.range.start.character + 1,
    endLineNumber: serverResult.range.end.line + 1, endColumn: serverResult.range.end.character + 1,
  } : word ? { startLineNumber: position.lineNumber, startColumn: word.startColumn, endLineNumber: position.lineNumber, endColumn: word.endColumn } : null
  return { sections, symbolSection: detail, semanticOnly: !original.length, untranslated: projection.untranslated, originalSections: projection.originalSections, contents: hoverMarkdownStrings(sections), source: original.length ? '语言服务' : '语言服务语义信息', ...(range ? { range } : {}),
    ...(signature.text ? { signature: { value: signature.text, language: signature.language } } : {}),
    symbol: { ...(word ? { name: word.word } : {}), language, ...(category ? { category } : {}), ...(semanticCategory ? { semanticType: semanticToken.type } : {}), ...(signature.returnType ? { returnType: signature.returnType } : {}), ...(signature.type ? { type: signature.type } : {}), ...(typeExplanation ? { typeExplanation } : {}), ...(signature.parameters ? { parameters: signature.parameters } : {}), ...(attributes.length ? { attributes } : {}), ...(purpose ? { purpose } : {}), ...(localPurpose || !serverPurpose && declaration ? { purposeSource } : {}) },
    ...(serverResult?.documentation_translation && typeof serverResult.documentation_translation === 'object'
      ? { documentation_translation: { ...serverResult.documentation_translation } } : {}),
    ...(serverResult && Object.hasOwn(serverResult, '_code_agent_original') ? { _code_agent_original: serverResult._code_agent_original } : {}) }
}
