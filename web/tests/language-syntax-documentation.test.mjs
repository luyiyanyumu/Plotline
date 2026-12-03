import assert from 'node:assert/strict'
import test from 'node:test'
import { describeLanguageSyntax, supportedSyntaxLanguages } from '../src/lib/languageSyntaxDocumentation.js'

// Model the guarded Monaco 0.56 stateful classic+encoded APIs, not a fresh
// root-state regex. Browser acceptance also exercises the real pinned Monaco.
function fixture(line, language = 'python', { raw, encoded, ready = true, cheap = true, accurate = true } = {}) {
  const lexical = raw || [{ offset: 0, type: 'keyword', language }]
  const coloured = encoded || [{ offset: 0, end: line.length, type: 0, language }]
  let stateAccurate = accurate
  const calls = { force: [], raw: [], lines: [] }
  const state = { state: 'actual-start-of-line' }
  const tokens = {
    getTextLength: () => line.length,
    findTokenIndexAtOffset: offset => coloured.findIndex(item => item.offset <= offset && offset < item.end),
    getStandardTokenType: index => coloured[index]?.type,
    getLanguageId: index => coloured[index]?.language,
    getEndOffset: index => coloured[index]?.end,
  }
  const model = {
    getLanguageId: () => language,
    getLineCount: () => 500_000,
    getLineLength: () => line.length,
    getLineContent: number => { calls.lines.push(number); return line },
    getValue: () => { throw Error('Whole-document reads are forbidden') },
    tokenization: {
      hasTokens: ready,
      hasAccurateTokensForLine: () => stateAccurate,
      isCheapToTokenize: () => cheap,
      forceTokenization: number => { calls.force.push(number); stateAccurate = true },
      getLineTokens: () => tokens,
      tokens: { get: () => ({ _tokenizer: {
        getStartState: () => state,
        tokenizationSupport: { tokenize: (text, hasEOL, supplied) => {
          calls.raw.push({ text, hasEOL, supplied })
          assert.equal(supplied, state)
          return { tokens: lexical }
        } },
      } }) },
    },
  }
  return { model, calls, state, tokens }
}
const at = (model, column = 1, lineNumber = 1, token) => describeLanguageSyntax({ model, position: { lineNumber, column }, token })

test('supported list is a stable 17-language opt-in set', () => {
  assert.deepEqual(supportedSyntaxLanguages, ['python', 'javascript', 'typescript', 'go', 'rust', 'c', 'cpp', 'csharp', 'php', 'ruby', 'kotlin', 'swift', 'dart', 'lua', 'shell', 'powershell', 'sql'])
  assert.ok(Object.isFrozen(supportedSyntaxLanguages))
})

test('each supported language provides a verified keyword explanation without a language server', () => {
  const samples = { python: 'def read():', javascript: 'const value = {}', typescript: 'interface Item {}', go: 'defer close(file)', rust: 'impl Item {}', c: 'struct Item {}', cpp: 'template <class T>', csharp: 'using System;', php: 'function read() {}', ruby: 'def read', kotlin: 'fun read() {}', swift: 'func read() {}', dart: 'final value = []', lua: 'local value', shell: 'if test -f value', powershell: 'function Read-Value {}', sql: 'SELECT value FROM items' }
  for (const [language, line] of Object.entries(samples)) {
    const { model } = fixture(line, language), hover = at(model, 2)
    assert.ok(hover, language)
    assert.ok(hover.symbol.purpose.length > 8, language)
    assert.equal(hover.localOnly, true)
    assert.equal(hover.symbol.language, language)
    assert.equal(hover.source.endsWith('语法说明'), true)
    assert.equal(hover.contents[0].isTrusted, false)
    assert.equal(hover.contents[0].supportHtml, false)
    assert.deepEqual(hover.originalSections, [])
  }
})

test('semantic distinctions are language-specific and avoid common false guarantees', () => {
  const meaning = (line, language, column = 1) => at(fixture(line, language).model, column).symbol.purpose
  assert.match(meaning('const value = {}', 'javascript'), /不能重新赋值.*对象的属性仍可修改/)
  assert.match(meaning('const int value', 'c'), /const 所修饰的部分/)
  assert.match(meaning('final value = []', 'dart'), /赋值一次.*对象仍可能可变/)
  assert.match(meaning('defer close(file)', 'go'), /实参.*先求值并保存/)
  assert.match(meaning('left is right', 'python', 6), /同一个对象.*==/)
  assert.match(meaning('async function read() {}', 'javascript'), /Promise/)
  assert.match(meaning('async Task Read()', 'csharp'), /不保证创建新线程/)
})

test('punctuation identifies the longest operator, not a substring or neighboring punctuation', () => {
  for (const [language, line, name, column] of [
    ['javascript', 'value ??= next', '??=', 8], ['javascript', 'value?.field', '?.', 7],
    ['javascript', 'left === right', '===', 8], ['javascript', 'value => result', '=>', 8],
    ['go', 'value := read()', ':=', 8], ['rust', 'value..=last', '..=', 8],
    ['php', 'value?->field', '?->', 7], ['swift', 'value..<last', '..<', 7],
  ]) {
    const { model } = fixture(line, language, { raw: [{ offset: 0, type: 'delimiter', language }] })
    const hover = at(model, column)
    assert.equal(hover?.symbol.name, name, line)
    assert.equal(hover.symbol.category, '运算符')
    assert.equal(line.slice(hover.range.startColumn - 1, hover.range.endColumn - 1), name)
  }
  assert.equal(at(fixture('a >>>= b', 'javascript', { raw: [{ offset: 0, type: 'delimiter', language: 'javascript' }] }).model, 5), null)
})

test('Python default punctuation tokens may explain operators, but never unverified keyword-like names', () => {
  const operator = fixture('value // 2', 'python', { raw: [{ offset: 0, type: '', language: 'python' }] })
  assert.match(at(operator.model, 7).symbol.purpose, /向下取整/)
  for (const type of ['', 'identifier', 'variable', 'string', 'comment', 'regexp']) {
    assert.equal(at(fixture('def', 'python', { raw: [{ offset: 0, type, language: 'python' }] }).model), null, type)
  }
})

test('actual lexical keywords override neither encoded strings/comments nor embedded languages', () => {
  for (const type of [1, 2, 3]) {
    assert.equal(at(fixture('def', 'python', { encoded: [{ offset: 0, end: 3, type, language: 'python' }] }).model), null)
  }
  assert.equal(at(fixture('def', 'python', { encoded: [{ offset: 0, end: 3, type: 0, language: 'html' }] }).model), null)
  assert.equal(at(fixture('def', 'python', { raw: [{ offset: 0, type: 'keyword', language: 'html' }] }).model), null)
})

test('stateful multiline strings and comments remain excluded without scanning prior document lines', () => {
  for (const [type, lexical] of [[1, 'comment.python'], [2, 'string.python']]) {
    const sample = fixture('  def async None', 'python', {
      raw: [{ offset: 0, type: lexical, language: 'python' }],
      encoded: [{ offset: 0, end: 16, type, language: 'python' }],
    })
    assert.equal(at(sample.model, 4, 40_000), null)
    assert.deepEqual(sample.calls.lines, [40_000])
    assert.equal(sample.calls.raw.length, 1)
  }
})

test('only the exact covered tokens can establish a complete operator', () => {
  const raw = [{ offset: 0, type: 'delimiter', language: 'javascript' }, { offset: 3, type: 'string', language: 'javascript' }]
  assert.equal(at(fixture('a ?? b', 'javascript', { raw }).model, 3), null)
  const encoded = [{ offset: 0, end: 3, type: 0, language: 'javascript' }, { offset: 3, end: 6, type: 2, language: 'javascript' }]
  assert.equal(at(fixture('a ?? b', 'javascript', { encoded }).model, 3), null)
})

test('member names, object keys, sigils, and raw identifiers do not become syntax explanations', () => {
  for (const [language, line, word] of [
    ['javascript', 'item.const', 'const'], ['javascript', 'item?.let', 'let'],
    ['javascript', '({ const: value })', 'const'], ['typescript', 'item.interface', 'interface'],
    ['javascript', '({ const() {} })', 'const'], ['javascript', 'var let = 1', 'let'],
    ['typescript', 'const readonly = true', 'readonly'], ['typescript', 'const as = true', 'as'],
    ['php', '$function', 'function'], ['php', '$item->function', 'function'],
    ['rust', 'r#type', 'type'], ['sql', 'items.select', 'select'],
  ]) {
    const { model } = fixture(line, language)
    assert.equal(at(model, line.indexOf(word) + 1), null, line)
  }
  assert.equal(at(fixture('echo if value', 'shell').model, 6), null)
  assert.ok(at(fixture('echo value; if test -f value', 'shell').model, 13))
})

test('contextual TypeScript words require the declaration form being explained', () => {
  assert.equal(at(fixture('type(value)', 'typescript').model), null)
  assert.equal(at(fixture('interface()', 'typescript').model), null)
  assert.ok(at(fixture('type Item = string', 'typescript').model))
  assert.ok(at(fixture('interface Item extends Base {}', 'typescript').model))
  assert.equal(at(fixture('async() {}', 'javascript').model), null)
  assert.ok(at(fixture('async () => value', 'javascript').model))
})

test('legal keyword-named JavaScript and TypeScript methods are not explained as control flow', () => {
  for (const language of ['javascript', 'typescript']) {
    for (const line of [
      '({ return() {} })', '({ if() {} })', '({ typeof() {} })',
      '({ return(value) {} })', '({ if (value) {} })',
      'class Item { typeof(value) {} }', '({ function() {} })',
    ]) {
      const word = /\b(return|if|typeof|function)\b/.exec(line)[0]
      assert.equal(at(fixture(line, language).model, line.indexOf(word) + 1), null, line)
    }
  }
  assert.equal(at(fixture('({ return(value): string {} })', 'typescript').model, 4), null)
  // When a single-line shape is ambiguous, withholding the syntax aid is safer
  // than assigning a method the semantics of the similarly spelled keyword.
  assert.equal(at(fixture('if (value) {', 'javascript').model), null)
  assert.match(at(fixture('return(value);', 'javascript').model).symbol.purpose, /结束当前函数/)
  assert.match(at(fixture('typeof(value);', 'javascript').model).symbol.purpose, /类型标签/)
})

test('SQL and PowerShell case-insensitive words preserve their original spelling', () => {
  assert.equal(at(fixture('SeLeCt item', 'sql').model).symbol.name, 'SeLeCt')
  assert.equal(at(fixture('FuNcTiOn Read-Item {}', 'powershell').model).symbol.name, 'FuNcTiOn')
  assert.equal(at(fixture('DEF read()', 'python').model), null)
})

test('UTF-16 columns and precise line ranges do not consume whitespace or adjacent identifiers', () => {
  const { model } = fixture('😀 const value = 1', 'javascript')
  assert.deepEqual(at(model, 5, 21).range, { startLineNumber: 21, endLineNumber: 21, startColumn: 4, endColumn: 9 })
  assert.equal(at(model, 3), null)
  assert.equal(at(model, 9), null)
  assert.equal(at(fixture('define', 'python').model), null)
  assert.equal(at(fixture('my_const', 'javascript').model, 5), null)
})

test('cheap missing tokenization can finish one line, expensive or unknown work never runs', () => {
  const cheap = fixture('def read()', 'python', { accurate: false })
  assert.ok(at(cheap.model, 1, 12))
  assert.deepEqual(cheap.calls.force, [12])
  for (const settings of [{ accurate: false, cheap: false }, { ready: false }]) {
    const sample = fixture('def read()', 'python', settings)
    assert.equal(at(sample.model), null)
    assert.equal(sample.calls.force.length, 0)
    assert.equal(sample.calls.raw.length, 0)
  }
  const long = fixture('def' + ' '.repeat(3000), 'python', { accurate: false })
  assert.equal(at(long.model), null)
  assert.equal(long.calls.force.length, 0)
})

test('unsupported tokenizer shape, missing state, malformed token streams, and failures fail shut', () => {
  const absent = fixture('def', 'python'); delete absent.model.tokenization.tokens
  assert.equal(at(absent.model), null)
  const noState = fixture('def', 'python'); noState.model.tokenization.tokens.get = () => ({ _tokenizer: { getStartState: () => null } })
  assert.equal(at(noState.model), null)
  for (const raw of [[], [{ offset: 1, type: 'keyword', language: 'python' }], [{ offset: 0, type: 'keyword', language: 'python' }, { offset: 0, type: 'keyword', language: 'python' }], [{ offset: 0, type: 'keyword' }]]) {
    assert.equal(at(fixture('def', 'python', { raw }).model), null)
  }
  const throws = fixture('def', 'python'); throws.model.tokenization.getLineTokens = () => { throw Error('closed') }
  assert.equal(at(throws.model), null)
})

test('cancelled, disposed, unsupported, invalid, and very long line requests avoid tokenizer work', () => {
  const sample = fixture('def', 'python')
  assert.equal(at(sample.model, 1, 1, { isCancellationRequested: true }), null)
  sample.model.isDisposed = () => true
  assert.equal(at(sample.model), null)
  assert.equal(sample.calls.lines.length, 0)
  assert.equal(at(fixture('def', 'plaintext').model), null)
  for (const position of [{ lineNumber: 0, column: 1 }, { lineNumber: 1, column: 0 }, { lineNumber: 1.5, column: 1 }, { lineNumber: 1, column: 4 }]) {
    assert.equal(describeLanguageSyntax({ model: fixture('def').model, position }), null)
  }
  const long = fixture('def' + ' '.repeat(20_000))
  assert.equal(at(long.model), null)
  assert.equal(long.calls.lines.length, 0)
})

test('a cancellation arriving during tokenization suppresses the result', () => {
  const sample = fixture('def'), token = { isCancellationRequested: false }, original = sample.model.tokenization.tokens.get
  sample.model.tokenization.tokens.get = () => { token.isCancellationRequested = true; return original() }
  assert.equal(at(sample.model, 1, 1, token), null)
})
