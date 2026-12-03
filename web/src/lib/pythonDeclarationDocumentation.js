// Small, current-line facts for documented Python assignments. This is not a
// binding resolver: references and declarations without a verified LSP category
// cannot borrow prose from another same-named variable.
const identifier = /^[\p{L}\p{Nl}_][\p{L}\p{Nl}\p{N}\p{Mn}\p{Mc}_]*$/u
const controls = /^(?:!|(?:type|coding|encoding|pylint|pyright|mypy|fmt|ruff|isort|noqa)\s*[:=]|(?:noqa|nosec|pragma|copyright|license|region|endregion|vim|vi|emacs)\b)/i
const MAX_LINE = 4096

function lineTokens(model, number, line) {
  const part = model.tokenization
  if (!part || typeof part.hasAccurateTokensForLine !== 'function') return null
  if (!part.hasAccurateTokensForLine(number)) {
    // Forcing an arbitrary far-away line can tokenize the entire prefix.
    if (!part.isCheapToTokenize?.(number) || line.length >= 2048) return null
    part.forceTokenization?.(number)
  }
  if (!part.hasTokens || !part.hasAccurateTokensForLine(number)) return null
  const tokens = part.getLineTokens?.(number)
  return tokens?.getTextLength?.() === line.length ? tokens : null
}

function spanType(tokens, start, end, expected) {
  if (!tokens || typeof tokens.findTokenIndexAtOffset !== 'function'
    || typeof tokens.getStandardTokenType !== 'function' || typeof tokens.getLanguageId !== 'function'
    || typeof tokens.getEndOffset !== 'function') return false
  for (let offset = start; offset < end;) {
    const index = tokens.findTokenIndexAtOffset(offset)
    if (tokens.getStandardTokenType(index) !== expected || tokens.getLanguageId(index) !== 'python') return false
    const next = tokens.getEndOffset(index)
    if (!Number.isInteger(next) || next <= offset) return false
    offset = next
  }
  return true
}

function boundedLine(model, number, limit = MAX_LINE) {
  if (model.getLineLength && model.getLineLength(number) > limit) return null
  const value = model.getLineContent?.(number)
  return typeof value === 'string' && value.length <= limit ? value : null
}

export function pythonDeclarationDocumentation({ model, position, word, signature } = {}) {
  if (!model || model.isDisposed?.() || model.getLanguageId?.() !== 'python' || signature?.category !== 'variable'
    || !Number.isInteger(position?.lineNumber) || position.lineNumber < 1
    || !Number.isInteger(position?.column) || position.column < 1) return null
  const version = model.getVersionId?.()
  try {
    if (model.getLineCount && position.lineNumber > model.getLineCount()) return null
    const line = boundedLine(model, position.lineNumber)
    if (line === null) return null
    const target = word || model.getWordAtPosition?.(position)
    if (!target || !identifier.test(target.word || '') || !Number.isInteger(target.startColumn)
      || !Number.isInteger(target.endColumn) || target.startColumn < 1 || target.endColumn <= target.startColumn
      || position.column < target.startColumn || position.column > target.endColumn
      || line.slice(target.startColumn - 1, target.endColumn - 1) !== target.word) return null
    const declaration = /^([ \t]*)([\p{L}\p{Nl}_][\p{L}\p{Nl}\p{N}\p{Mn}\p{Mc}_]*)(?:[ \t]*:[ \t]*[^=\r\n]+)?[ \t]*=(?!=)/u.exec(line)
    if (!declaration || declaration[2] !== target.word || declaration[1].length + 1 !== target.startColumn
      || /[!<>:]=$/.test(declaration[0])) return null
    const tokens = lineTokens(model, position.lineNumber, line), equals = declaration[0].length - 1
    if (!spanType(tokens, target.startColumn - 1, target.endColumn - 1, 0)
      || !spanType(tokens, equals, equals + 1, 0)) return null
    const comments = []
    for (let number = position.lineNumber - 1; number >= Math.max(1, position.lineNumber - 6); number--) {
      const value = boundedLine(model, number, 2048)
      if (value === null) break
      const comment = /^([ \t]*)#\s?(.*)$/.exec(value)
      if (!comment || comment[1] !== declaration[1]) break
      const body = comment[2].replace(/^:\s*/, '').trim()
      if (!body || controls.test(body) || /^[-* ]*coding\s*[:=]/i.test(body) || /^[-=*_]{3,}$/.test(body)) break
      const commentTokens = lineTokens(model, number, value)
      if (!spanType(commentTokens, comment[1].length, value.length, 1)) return null
      comments.unshift({ number, body })
    }
    const purpose = comments.map(item => item.body).join(' ').replace(/^(?:作用|用途|功能)\s*[:：]\s*/, '').trim()
    if (!/\p{Script=Han}/u.test(purpose) || model.isDisposed?.() || model.getVersionId?.() !== version) return null
    const characters = Array.from(purpose)
    return { purpose: characters.slice(0, 360).join('') + (characters.length > 360 ? '…' : ''), purposeLine: comments[0].number }
  } catch { return null }
}

const scalar = {
  str: ['字符串', '字符串类型，用于表示文本。'],
  int: ['整数', '整数类型，用于表示整数值。'],
  float: ['浮点数', '浮点数类型，用于表示近似的实数值。'],
  bool: ['布尔值', '布尔类型，取值为 True 或 False。'],
  bytes: ['字节序列', '字节序列类型，用于表示二进制数据。'],
  None: ['空值', '空值类型，表示没有值。'],
  Any: ['任意类型', '任意类型；未限制可取的值类型。'],
  Unknown: ['尚未确定的类型', '类型尚未确定，尚无足够信息推断具体类型。'],
}
const typeAliases = { Dict: 'dict', List: 'list', Tuple: 'tuple', Set: 'set', FrozenSet: 'frozenset', NoneType: 'None' }
function splitType(value, separator) {
  let depth = 0, start = 0
  const parts = []
  for (let index = 0; index < value.length; index++) {
    if (value[index] === '[') depth++
    else if (value[index] === ']' && --depth < 0) return null
    else if (value[index] === separator && depth === 0) { parts.push(value.slice(start, index).trim()); start = index + 1 }
  }
  if (depth) return null
  parts.push(value.slice(start).trim())
  return parts.every(Boolean) ? parts : null
}
function typeFacts(value, depth = 0) {
  if (depth > 4 || !value || value.length > 240 || !/^[\w.\[\],| ]+$/.test(value)) return null
  value = value.trim().replace(/^(?:typing|builtins)\./, '')
  const union = splitType(value, '|')
  if (!union) return null
  if (union.length > 1) {
    if (union.length > 3) return null
    const members = union.map(item => typeFacts(item, depth + 1))
    if (members.some(item => !item)) return null
    const label = members.map(item => item.label).join('或')
    return { label, explanation: `联合类型，可为${label}。` }
  }
  const name = /^([A-Za-z_][\w]*)(?:\[(.+)\])?$/.exec(value)
  if (!name) return null
  const root = typeAliases[name[1]] || name[1], args = name[2] === undefined ? [] : splitType(name[2], ',')
  if (!args) return null
  if (Object.hasOwn(scalar, root)) return args.length ? null : { label: scalar[root][0], explanation: scalar[root][1] }
  const labels = { dict: '字典', list: '列表', tuple: '元组', set: '集合', frozenset: '不可变集合' }
  if (!Object.hasOwn(labels, root)) return null
  if (!args.length) return { label: labels[root], explanation: root === 'dict' ? '字典类型，用键关联相应的值。' : `${labels[root]}类型。` }
  if (root === 'dict') {
    if (args.length !== 2) return null
    const key = typeFacts(args[0], depth + 1), item = typeFacts(args[1], depth + 1)
    if (!key || !item) return null
    return { label: '字典', explanation: `字典；键为${key.label}，${args[1] === 'Unknown' ? '值类型尚未确定' : `值为${item.label}`}。` }
  }
  if (root !== 'tuple' && args.length !== 1 || args.length > 12) return null
  const repeated = root === 'tuple' && args.length === 2 && args[1] === '...'
  const members = (repeated ? args.slice(0, 1) : args).map(item => typeFacts(item, depth + 1))
  if (members.some(item => !item)) return null
  const description = root === 'tuple' && !repeated ? `按顺序声明${args.length}个元素的类型` : `元素为${members[0].label}`
  return { label: labels[root], explanation: `${labels[root]}；${description}。` }
}

export function pythonTypeExplanation(type) {
  if (typeof type !== 'string') return ''
  return typeFacts(type)?.explanation || ''
}
