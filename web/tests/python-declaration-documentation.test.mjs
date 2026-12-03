import assert from 'node:assert/strict'
import test from 'node:test'
import { pythonDeclarationDocumentation, pythonTypeExplanation } from '../src/lib/pythonDeclarationDocumentation.js'

function fixture(lines, { types = {}, languages = {}, accurate = true, cheap = true, hasTokens = true, language = 'python', mutate = false } = {}) {
  const calls = { lines: [], forced: [] }, pending = new Set(), source = [...lines]
  const model = {
    version: 1,
    getLanguageId: () => language,
    getVersionId() { return this.version },
    isDisposed: () => false,
    getLineCount: () => 500000,
    getLineLength: number => (source[number - 1] || '').length,
    getLineContent(number) { calls.lines.push(number); if (mutate) this.version++; return source[number - 1] || '' },
    getValue() { throw new Error('Whole-document reads forbidden') },
    tokenization: {
      hasTokens,
      hasAccurateTokensForLine: number => accurate || pending.has(number),
      isCheapToTokenize: () => cheap,
      forceTokenization(number) { calls.forced.push(number); pending.add(number) },
      getLineTokens(number) {
        const line = source[number - 1] || '', hash = line.indexOf('#')
        const pieces = types[number] !== undefined ? [{ start: 0, end: line.length, type: types[number] }]
          : /^\s*#/.test(line) ? [...(hash ? [{ start: 0, end: hash, type: 0 }] : []), { start: hash, end: line.length, type: 1 }]
            : [{ start: 0, end: line.length, type: 0 }]
        return {
          getTextLength: () => line.length,
          findTokenIndexAtOffset: offset => pieces.findIndex(item => item.start <= offset && offset < item.end),
          getStandardTokenType: index => pieces[index]?.type,
          getLanguageId: () => languages[number] || language,
          getEndOffset: index => pieces[index]?.end,
        }
      },
    },
  }
  return { model, calls, source }
}
function explain(lines, name = 'SCHEDULES', options = {}, lineNumber = lines.length) {
  const file = fixture(lines, options), line = lines[lineNumber - 1], startColumn = line.indexOf(name) + 1
  const word = { word: name, startColumn, endColumn: startColumn + name.length }
  return { ...file, result: pythonDeclarationDocumentation({ model: file.model,
    position: { lineNumber, column: startColumn + 1 }, word, signature: { category: 'variable' } }) }
}

test('the screenshot dictionary assignment uses only its immediately attached Chinese comment', () => {
  const lines = ['# 备份计划（显示文字、备份 cron 时间、同步 cron 时间）', 'SCHEDULES = {']
  const { result, calls, source } = explain(lines)
  assert.deepEqual(result, { purpose: '备份计划（显示文字、备份 cron 时间、同步 cron 时间）', purposeLine: 1 })
  assert.deepEqual(source, lines)
  assert.ok(calls.lines.length <= 2)
})

test('same-indent multi-line author comments and annotated assignments retain their exact evidence line', () => {
  const lines = ['def configure():', '    # 用途：保存备份选项。', '    # 显示文字和两组时间表达式。', '    schedules: dict[str, tuple[str, str | None, str | None]] = {}']
  assert.deepEqual(explain(lines, 'schedules').result, { purpose: '保存备份选项。 显示文字和两组时间表达式。', purposeLine: 2 })
  assert.equal(explain(['#: 临时值的说明。', 'value = 2'], 'value').result.purpose, '临时值的说明。')
})

test('references, same-name outer variables and differently indented comments cannot provide a purpose', () => {
  assert.equal(explain(['# 外层备份说明', 'SCHEDULES = {}', 'def other():', '    SCHEDULES = {}']).result, null)
  assert.equal(explain(['# 外层备份说明', 'SCHEDULES = {}', 'print(SCHEDULES)']).result, null)
  assert.equal(explain(['# 外层备份说明', '    SCHEDULES = {}']).result, null)
  assert.equal(explain(['# 模块备份说明', 'other = 1', 'SCHEDULES = {}']).result, null)
  assert.equal(explain(['# 模块备份说明', '', 'SCHEDULES = {}']).result, null)
})

test('strings, multiline strings, f-string text and comments are excluded using actual current token kinds', () => {
  for (const lines of [
    ['"""', '# 中文说明', 'SCHEDULES = {}'],
    ['value = f"""', '# 中文说明', 'SCHEDULES = {}'],
  ]) assert.equal(explain(lines, 'SCHEDULES', { types: { 2: 2, 3: 2 } }).result, null)
  assert.equal(explain(['# 中文说明', 'SCHEDULES = {}'], 'SCHEDULES', { types: { 2: 1 } }).result, null)
  assert.equal(explain(['# 中文说明', 'SCHEDULES = {}'], 'SCHEDULES', { types: { 1: 2 } }).result, null)
  assert.equal(explain(['"# 中文说明"', 'SCHEDULES = {}']).result, null)
  assert.equal(explain(['# 中文说明', 'SCHEDULES = {}'], 'SCHEDULES', { languages: { 2: 'javascript' } }).result, null)
})

test('compiler, formatter, linter and file-control comments never become variable documentation', () => {
  for (const value of ['type: ignore # 中文', 'coding: utf-8 # 中文', '-*- coding: utf-8 -*- 中文', 'pyright: ignore # 中文', 'noqa: F401 # 中文', 'fmt: off # 中文', 'ruff: noqa # 中文', 'isort: skip # 中文', '!python 中文', 'Copyright 中文', 'region 中文']) {
    assert.equal(explain(['# ' + value, 'SCHEDULES = {}']).result, null, value)
  }
  assert.equal(explain(['# Real English documentation.', 'SCHEDULES = {}']).result, null)
})

test('only exact simple assignment declarations with real variable signatures qualify', () => {
  for (const line of ['holder.SCHEDULES = {}', 'SCHEDULES == other', 'SCHEDULES := {}', 'SCHEDULES += {}', 'SCHEDULES: dict[str, int]', 'other = SCHEDULES']) {
    assert.equal(explain(['# 中文说明', line]).result, null, line)
  }
  const { model } = fixture(['# 中文说明', 'SCHEDULES = {}'])
  const request = { model, position: { lineNumber: 2, column: 2 }, word: { word: 'SCHEDULES', startColumn: 1, endColumn: 10 } }
  assert.equal(pythonDeclarationDocumentation(request), null)
  assert.equal(pythonDeclarationDocumentation({ ...request, signature: { category: 'function' } }), null)
  assert.equal(pythonDeclarationDocumentation({ ...request, word: { word: 'OTHER', startColumn: 1, endColumn: 6 }, signature: { category: 'variable' } }), null)
  assert.equal(explain(['# 中文说明', 'SCHEDULES = {}'], 'SCHEDULES', { language: 'javascript' }).result, null)
})

test('outdated or unavailable tokens are rejected and only cheap exact lines may be forced', () => {
  const lines = ['# 中文说明', 'SCHEDULES = {}']
  assert.equal(explain(lines, 'SCHEDULES', { accurate: false, cheap: false }).result, null)
  assert.equal(explain(lines, 'SCHEDULES', { hasTokens: false }).result, null)
  const result = explain(lines, 'SCHEDULES', { accurate: false, cheap: true })
  assert.ok(result.result)
  assert.deepEqual(result.calls.forced, [2, 1])
  assert.equal(explain(lines, 'SCHEDULES', { mutate: true }).result, null)
})

test('Unicode names, astral comment characters and comment source ranges use UTF-16 columns', () => {
  const lines = ['    # 🧭 保存计划字典', '    计划 = {}']
  assert.deepEqual(explain(lines, '计划').result, { purpose: '🧭 保存计划字典', purposeLine: 1 })
})

test('lookups are bounded to six comment lines and never request whole-file text or long lines', () => {
  const lines = Array.from({ length: 8 }, (_, index) => '# 说明' + index).concat('SCHEDULES = {}')
  const result = explain(lines)
  assert.equal(result.result.purposeLine, 3)
  assert.ok(result.calls.lines.length <= 7)
  assert.equal(result.result.purpose.includes('说明0'), false)
  const long = explain(['# 中文说明', 'SCHEDULES = ' + 'x'.repeat(5000)])
  assert.equal(long.result, null)
  assert.deepEqual(long.calls.lines, [])
  assert.equal(explain(['# ' + '说明'.repeat(1500), 'SCHEDULES = {}']).result, null)
})

test('source prose remains literal data and long summaries have a bounded preview', () => {
  const text = '中文 ![图](https://example.invalid/x) <script>run()</script> $(run-command)'
  assert.equal(explain(['# ' + text, 'SCHEDULES = {}']).result.purpose, text)
  const result = explain(['# ' + '中文'.repeat(300), 'SCHEDULES = {}']).result
  assert.equal(Array.from(result.purpose).length, 361)
  assert.equal(result.purpose.endsWith('…'), true)
})

test('known built-in type descriptions preserve Unknown and never guess tuple values from a name', () => {
  assert.match(pythonTypeExplanation('dict[str, Unknown]'), /字典.*键为字符串.*值类型尚未确定/)
  assert.doesNotMatch(pythonTypeExplanation('dict[str, Unknown]'), /元组|三个|时间|备份/)
  for (const [value, description] of [['list[str]', /列表.*字符串/], ['tuple[str, int, None]', /元组.*3个/], ['tuple[str, ...]', /元组.*字符串/], ['str', /字符串/], ['int', /整数/], ['None', /空值/], ['Any', /任意类型/], ['Unknown', /尚未确定/], ['str | None', /字符串或空值/]]) {
    assert.match(pythonTypeExplanation(value), description, value)
  }
  assert.match(pythonTypeExplanation('dict[str, tuple[str, str | None, str | None]]'), /字典.*元组/)
})

test('unknown, malformed, deeply nested and complex annotations do not receive invented explanations', () => {
  for (const value of [undefined, null, 42, '', 'AppConfig', 'dict[str, AppConfig]', 'Callable[[str], int]', 'Literal["daily"]', 'dict[str Unknown]', 'dict[str, int', 'str]', 'list[int, str]', 'int[str]', 'tuple[', 'dict[str, list[list[list[list[list[str]]]]]]', '<img src=x>']) {
    assert.equal(pythonTypeExplanation(value), '', String(value))
  }
})
