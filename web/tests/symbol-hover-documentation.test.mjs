import assert from 'node:assert/strict'
import test from 'node:test'
import { describeSymbolHover, chineseDocumentationProjection } from '../src/lib/symbolHoverDocumentation.js'
import { compactSymbolHover } from '../src/lib/compactSymbolHover.js'
import { buildFullSymbolDocumentation } from '../src/lib/fullSymbolDocumentation.js'

function model(language, name = 'read') {
  return { getLanguageId: () => language, getValue: () => name,
    getWordAtPosition: () => ({ word: name, startColumn: 1, endColumn: name.length + 1 }) }
}

test('all supported languages share verified symbol details without losing complete LSP documentation or code', () => {
  for (const [language, signature] of [
    ['python', 'def read(value: str) -> str'], ['typescript', 'function read(value: string): string'],
    ['javascript', 'function read(value)'], ['go', 'func read(value string) string'],
    ['rust', 'pub fn read(value: &str) -> String'], ['c', 'char *read(const char *value)'],
    ['cpp', 'std::string read(const std::string &value)'], ['lua', 'function read(value)'],
  ]) {
    const document = '根据调用者提供的值读取内容。\n\n' + '完整的详细中文说明。'.repeat(500) + '\n\n```' + language + '\n' + signature + '\n```'
    const serverResult = { contents: [{ language, value: signature }, { kind: 'markdown', value: document }],
      documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' },
      _code_agent_original: { contents: 'Original documentation.' } }
    const snapshot = JSON.stringify(serverResult)
    const hover = describeSymbolHover({ model: model(language), position: { lineNumber: 1, column: 2 }, serverResult,
      semanticToken: { type: 'function', modifiers: ['async', 'deprecated'] } })
    assert.equal(hover.symbol.name, 'read')
    assert.equal(hover.symbol.language, language)
    assert.equal(hover.symbol.category, '函数')
    assert.deepEqual(hover.symbol.attributes, ['异步', '已弃用'])
    assert.equal(hover.symbol.purpose, '根据调用者提供的值读取内容。')
    assert.deepEqual(hover.sections.slice(-2), [{ kind: 'code', language, value: signature }, serverResult.contents[1]])
    assert.equal(hover.sections.at(-1).value, document)
    assert.deepEqual(hover._code_agent_original, serverResult._code_agent_original)
    assert.equal(hover.documentation_translation.status, 'ready')
    assert.equal(JSON.stringify(serverResult), snapshot)
    assert.ok(hover.contents.every(section => section.isTrusted === false && section.supportHtml === false))
  }
})

test('unknown categories and signature-only responses never become invented behavior or return types', () => {
  const hover = describeSymbolHover({ model: model('some-language', 'getUser'), position: { lineNumber: 1, column: 2 },
    serverResult: { contents: { language: 'some-language', value: 'getUser(42)' } },
    semanticToken: { type: 'vendor-token', modifiers: ['vendor-flag'] } })
  assert.equal(hover.symbol.name, 'getUser')
  assert.equal(hover.symbol.category, undefined)
  assert.equal(hover.symbol.attributes, undefined)
  assert.equal(hover.symbol.purpose, undefined)
  assert.doesNotMatch(hover.sections[0].value, /作用：|返回类型|读取用户/)
  const noName = describeSymbolHover({ model: { ...model('python'), getWordAtPosition: () => ({ word: 'unproven', startColumn: 1, endColumn: 9 }) },
    position: { lineNumber: 1, column: 2 }, serverResult: { contents: 'Actual documentation.' } })
  assert.equal(noName.symbol.name, undefined)
})

test('service modifiers refine binding names without inventing language-specific constants or local scope', () => {
  for (const language of ['typescript', 'python', 'rust', 'cpp', 'csharp', 'go']) {
    for (const [type, flags, category] of [
      ['variable', [], '变量'], ['variable', ['readonly'], '只读变量'],
      ['variable', ['static'], '静态变量'], ['variable', ['static', 'readonly'], '只读静态变量'],
      ['field', [], '成员变量'], ['field', ['readonly'], '只读成员变量'],
      ['field', ['static'], '静态变量'], ['field', ['readonly', 'static'], '只读静态变量'],
      ['property', [], '属性'], ['property', ['readonly'], '只读属性'],
      ['property', ['static'], '静态属性'], ['property', ['readonly', 'static'], '只读静态属性'],
      ['parameter', ['readonly'], '参数'], ['enumMember', [], '枚举常量'],
    ]) {
      const serverResult = { contents: { language, value: 'SET_CREATE_TIME' } }
      const semanticToken = { type, modifiers: flags }
      const before = JSON.stringify({ serverResult, semanticToken })
      const hover = describeSymbolHover({ model: model(language, 'SET_CREATE_TIME'), position: { lineNumber: 1, column: 2 },
        serverResult, semanticToken })
      assert.equal(hover.symbol.category, category, `${language}: ${type}/${flags}`)
      assert.equal(hover.symbol.semanticType, type)
      assert.match(hover.sections[0].value, /语言服务语义信息/)
      assert.doesNotMatch(hover.sections[0].value, /类常量|局部变量/)
      assert.deepEqual(hover.sections.at(-1), { kind: 'code', language, value: 'SET_CREATE_TIME' })
      if (flags.includes('readonly')) assert.ok(hover.symbol.attributes.includes('只读'))
      if (flags.includes('static')) assert.ok(hover.symbol.attributes.includes('静态'))
      assert.equal(JSON.stringify({ serverResult, semanticToken }), before)
    }
  }
})

test('uppercase names, readonly examples and unrelated modifiers cannot change a binding category', () => {
  const contents = { kind: 'markdown', value: '(variable) SET_CREATE_TIME: string\n\n中文说明。\n\n```typescript\nclass Example { static readonly value = 1 }\n```' }
  const hover = describeSymbolHover({ model: model('typescript', 'SET_CREATE_TIME'), position: { lineNumber: 1, column: 2 },
    serverResult: { contents }, semanticToken: { type: 'variable', modifiers: ['defaultLibrary', 'declaration', 'deprecated'] } })
  assert.equal(hover.symbol.category, '变量')
  assert.deepEqual(hover.symbol.attributes, ['标准库', '声明位置', '已弃用'])
  assert.equal(hover.sections.at(-1).value, contents.value)
  assert.doesNotMatch(hover.sections[0].value, /常量|静态变量|只读变量|局部变量/)
  const unknown = describeSymbolHover({ model: model('typescript'), position: { lineNumber: 1, column: 2 },
    serverResult: { contents: '说明。' }, semanticToken: { type: 'vendor-binding', modifiers: ['static', 'readonly'] } })
  assert.equal(unknown.symbol.category, undefined)
  assert.equal(unknown.symbol.semanticType, undefined)
})

test('pending and failed translation status is visible without claiming model translation succeeded', () => {
  for (const [status, label] of [['pending', '正在翻译中文说明'], ['failed', '翻译失败']]) {
    const hover = describeSymbolHover({ model: model('rust'), position: { lineNumber: 1, column: 2 },
      serverResult: { contents: { kind: 'plaintext', value: 'Returns a readable value.' },
        documentation_translation: { language: 'zh-CN', source: 'configured-model', status } } })
    assert.ok(hover.sections.some(section => section.value.includes(label)))
    assert.equal(hover.documentation_translation.status, status)
    assert.ok(!hover.sections.some(section => section.value.includes('模型翻译，')))
    assert.ok(!hover.sections.some(section => section.value.includes('Returns a readable value.')))
    assert.ok(hover.originalSections.some(section => section.value === 'Returns a readable value.'))
  }
})

test('Chinese projection retains code examples and mixed technical Chinese while preserving all unready prose', () => {
  const contents = [
    { language: 'typescript', value: 'function read(value: string): Promise<string>' },
    { kind: 'markdown', value: '使用 Promise 返回读取结果。\n\nReturns the result asynchronously.\n\n```typescript\nconst value = await read("English identifier");\n```\n\n参数 `value` 是输入字符串。' },
    { kind: 'plaintext', value: '<strong>This is literal original documentation.</strong>' },
  ]
  const before = JSON.stringify(contents)
  const result = chineseDocumentationProjection({ contents }, 'typescript')
  assert.match(result.sections.map(section => section.value).join('\n'), /使用 Promise|参数 `value`/)
  assert.match(result.sections.map(section => section.value).join('\n'), /English identifier/)
  assert.doesNotMatch(result.sections.map(section => section.value).join('\n'), /Returns the result asynchronously|literal original documentation/)
  assert.equal(result.untranslated, true)
  assert.deepEqual(result.originalSections, [{ kind: 'code', language: 'typescript', value: contents[0].value }, ...contents.slice(1)])
  assert.equal(JSON.stringify(contents), before)
})

test('realistic package import receipts keep translated introductions, complete details, and exact originals', () => {
  const introduction = '转换收到的请求。', detail = '此对象可以重复使用。'
  for (const [language, prefix, quote] of [
    ['python', '```python\nclass Converter()\n```\n---\n', ''],
    ['typescript', '\n```typescript\n(alias) class Converter\nimport Converter\n```\n', '> '],
    ['javascript', '\n```typescript\n(alias) class Converter\nimport Converter\n```\n', '> '],
  ]) {
    const contents = { kind: 'markdown', value: `${prefix}${quote}${introduction}\r\n\r\n${detail}` }
    const original = { kind: 'markdown', value: `${prefix}${quote}Converts the incoming request.\r\n\r\nThe object can be reused.` }
    const serverResult = { contents, _code_agent_original: { contents: original },
      documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' } }
    const document = describeSymbolHover({ model: model(language, 'Converter'), position: { lineNumber: 1, column: 2 }, serverResult })
    assert.equal(document.symbol.purpose, introduction, language)
    assert.ok(compactSymbolHover(document).contents[0].value.includes(introduction), language)
    const full = buildFullSymbolDocumentation(document)
    assert.ok(full.sections.some(section => section.value.includes(detail)), language)
    assert.equal(full.originalAvailable, true)
    assert.deepEqual(buildFullSymbolDocumentation(document, { original: true }).sections.map(section => section.value), [original.value])
  }

  const example = '> ```typescript\n> const unsafe = "示例仅供参考。"\n> ```'
  const document = describeSymbolHover({ model: model('typescript', 'Converter'), position: { lineNumber: 1, column: 2 },
    serverResult: { contents: example } })
  assert.equal(document.symbol.purpose, undefined, 'quoted code is still code')
})

test('unavailable translated prose never fabricates Chinese purpose or successful translation status', () => {
  const hover = describeSymbolHover({ model: model('python'), position: { lineNumber: 1, column: 2 },
    serverResult: { contents: [{ language: 'python', value: 'def read() -> str' }, 'Returns a readable value.'] } })
  assert.equal(hover.symbol.purpose, undefined)
  assert.equal(hover.symbol.returnType, 'str')
  assert.equal(hover.documentation_translation, undefined)
  assert.ok(hover.sections.some(section => section.value.includes('尚未翻译')))
  assert.ok(hover.originalSections.some(section => section.value === 'Returns a readable value.'))
})

test('local API help appears in hover and full documentation, with a separate language server translation state', () => {
  const position = { lineNumber: 1, column: 2 }
  const signature = 'class ArgumentParser(\n    prog: str | None = None,\n    usage: str | None = None\n)'
  const declaration = '```python\n' + signature + '\n```\n---\n'
  const original = { kind: 'markdown', value: declaration + 'Object for parsing command line strings into Python objects.' }
  const hoverInput = { model: model('python', 'ArgumentParser'), position }
  const raw = buildFullSymbolDocumentation(describeSymbolHover({ ...hoverInput, serverResult: { contents: original } }))
  assert.equal(raw.translationState.status, 'untranslated')
  assert.equal(raw.translationNotice, '语言服务文档尚未翻译。')

  const pending = { language: 'zh-CN', source: 'configured-model', status: 'pending', progressive: true, translated_parts: 0, total_parts: 1 }
  const hover = describeSymbolHover({ ...hoverInput,
    serverResult: { contents: original, documentation_translation: pending } })
  assert.match(hover.symbol.purpose, /命令行/)
  assert.equal(hover.symbol.purposeSource, '本地 API 摘要')
  assert.equal(hover.signature.value, signature)
  assert.deepEqual(hover.documentation_translation, pending)
  assert.match(compactSymbolHover(hover).contents[0].value, /\*\*作用\*\*[^\n]*命令行/)
  const full = buildFullSymbolDocumentation(hover)
  assert.equal(full.purpose, hover.symbol.purpose)
  assert.equal(full.translationState.status, 'pending')
  assert.deepEqual(full.translationState.progress, { translated: 0, total: 1 })
  assert.ok(full.provenance.some(entry => entry.label === '作用依据' && entry.value.includes('本地 API 摘要')))
  const url = 'https://docs.python.org/3.13/library/argparse.html#argparse.ArgumentParser'
  assert.ok(full.links.some(link => link.href === url && link.label === '官方 API 文档'))
  assert.deepEqual(buildFullSymbolDocumentation(hover, { original: true }).sections.map(section => section.value), [original.value])

  const translated = { kind: 'markdown', value: declaration + '将命令行字符串解析成 Python 对象。\n\n可以定义需要的参数。' }
  const ready = { language: 'zh-CN', source: 'configured-model', status: 'ready' }
  const updated = describeSymbolHover({ ...hoverInput,
    serverResult: { contents: translated, documentation_translation: ready, _code_agent_original: { contents: original } } })
  assert.equal(updated.symbol.purpose, '将命令行字符串解析成 Python 对象。')
  assert.deepEqual(updated.originalSections, [original])
  const localized = buildFullSymbolDocumentation(updated)
  assert.equal(localized.translationState.status, 'ready')
  assert.ok(localized.sections.some(section => section.value.includes('可以定义需要的参数。')))
  assert.ok(localized.links.some(link => link.href === url))
})

test('explicit server labels provide categories when semantic tokens are unavailable', () => {
  for (const [label, signature, category] of [
    ['function', 'read(value: string): string', '函数'], ['method', 'Reader.read(value: string): Set<string>', '方法'],
    ['class', 'Reader<T>', '类'], ['variable', 'read: string', '变量'], ['parameter', 'read: string | undefined', '参数'],
  ]) {
    const contents = { kind: 'markdown', value: `(${label}) ${signature}\n\n服务器提供的真实说明。` }
    const hover = describeSymbolHover({ model: model('typescript'), position: { lineNumber: 1, column: 2 }, serverResult: { contents } })
    assert.equal(hover.symbol.category, category)
    assert.equal(hover.symbol.semanticType, undefined)
    assert.equal(hover.symbol.purpose, '服务器提供的真实说明。')
    assert.match(hover.sections[0].value, /语言服务器签名/)
    assert.deepEqual(hover.sections.at(-1), contents)
  }
})

test('leading typed signatures expose only explicit return annotations and preserve original code', () => {
  for (const [language, signature, returnType, category] of [
    ['python', 'def read(value: str = ")", callback: Callable[[str], int] = len) -> tuple[str, int]:', 'tuple[str, int]', '函数'],
    ['typescript', 'function read(callback: (value: string) => number): Promise<Map<string, number>>', 'Promise<Map<string, number>>', '函数'],
    ['javascript', 'function read(value): Set<string>', 'Set<string>', '函数'],
    ['rust', 'pub async fn read(value: &str) -> Result<Vec<String>, Error>', 'Result<Vec<String>, Error>', '函数'],
    ['go', 'func read(value string) (string, error)', '(string, error)', '函数'],
    ['go', 'func (reader *Reader) Read(value string) string', 'string', '方法'],
  ]) {
    const contents = { language, value: signature }
    const hover = describeSymbolHover({ model: model(language), position: { lineNumber: 1, column: 2 }, serverResult: { contents } })
    assert.equal(hover.symbol.category, category, signature)
    assert.equal(hover.symbol.returnType, returnType, signature)
    assert.equal(hover.symbol.purpose, undefined)
    assert.match(hover.sections[0].value, /\*\*返回类型：\*\*/)
    assert.deepEqual(hover.sections.at(-1), { kind: 'code', language, value: signature })
  }
  const fenced = '```typescript\n(method) Reader.read(value: string): Promise<Set<string>>\n```\n\n完整中文说明。'
  const hover = describeSymbolHover({ model: model('typescript'), position: { lineNumber: 1, column: 2 }, serverResult: { contents: fenced },
    semanticToken: { type: 'function' } })
  assert.equal(hover.symbol.category, '函数', 'real semantic tokens retain precedence over signature labels')
  assert.equal(hover.symbol.semanticType, 'function')
  assert.equal(hover.symbol.returnType, 'Promise<Set<string>>')
  assert.equal(hover.sections.at(-1).value, fenced)
})

test('prose, later examples, incomplete signatures and ambiguous annotations do not invent facts', () => {
  for (const [language, contents, category] of [
    ['python', { kind: 'plaintext', value: '(function) This description explains how functions work.' }, undefined],
    ['typescript', { kind: 'markdown', value: '(class) This is a description of Reader.' }, undefined],
    ['python', { kind: 'markdown', value: '说明调用方式。\n\n```python\ndef read() -> int\n```' }, undefined],
    ['go', { language: 'go', value: 'func read() (value string, err error)' }, '函数'],
    ['typescript', { language: 'typescript', value: 'function read() { return "value" }' }, '函数'],
    ['python', { language: 'python', value: 'def read(value: str -> int' }, undefined],
    ['python', { language: 'python', value: 'def read() -> returns a value' }, '函数'],
  ]) {
    const hover = describeSymbolHover({ model: model(language), position: { lineNumber: 1, column: 2 }, serverResult: { contents } })
    assert.equal(hover.symbol.category, category, contents.value)
    assert.equal(hover.symbol.returnType, undefined, contents.value)
    assert.doesNotMatch(hover.sections[0].value, /返回类型/)
  }
})

test('explicit leading declarations expose variable and parameter types across languages', () => {
  for (const [language, signature, type, category = '变量'] of [
    ['python', '(variable) read: list[str]', 'list[str]'],
    ['python', '(parameter) read: str | None', 'str | None', '参数'],
    ['typescript', '(const) read: Promise<string>', 'Promise<string>'],
    ['javascript', '(property) read: number', 'number', '属性'],
    ['rust', "let read: &'a str", "&'a str"], ['go', 'var read []string', '[]string'],
    ['c', 'const char *read', 'const char *'], ['cpp', 'std::vector<int> read', 'std::vector<int>'],
    ['csharp', 'public readonly string read', 'string'], ['php', 'string $read', 'string'],
    ['kotlin', 'val read: String', 'String'], ['swift', 'var read: String?', 'String?'],
  ]) {
    const contents = { language, value: signature }
    const document = describeSymbolHover({ model: model(language), position: { lineNumber: 1, column: 2 }, serverResult: { contents } })
    assert.equal(document.symbol.type, type, signature)
    assert.equal(document.symbol.category, category, signature)
    assert.equal(document.symbol.purpose, undefined)
    assert.equal(document.signature.value, signature)
    assert.deepEqual(document.sections.at(-1), { ...contents, kind: 'code' })
  }
})

test('parameter facts and returns come from the same complete leading function declaration', () => {
  for (const [language, signature, returnType, parameters] of [
    ['python', 'def read(value: str, limit: int = 3) -> tuple[str, int]:', 'tuple[str, int]', [{ name: 'value', type: 'str' }, { name: 'limit', type: 'int' }]],
    ['typescript', 'function read(value: string, callback: (value: string) => number): Promise<string>', 'Promise<string>', [{ name: 'value', type: 'string' }, { name: 'callback', type: '(value: string) => number' }]],
    ['javascript', 'function read(value, ...rest)', undefined, [{ name: 'value' }, { name: '...rest' }]],
    ['go', 'func read(value string, limit int) (string, error)', '(string, error)', [{ name: 'value', type: 'string' }, { name: 'limit', type: 'int' }]],
    ['rust', 'pub fn read(value: &str, limit: usize) -> Result<String, Error>', 'Result<String, Error>', [{ name: 'value', type: '&str' }, { name: 'limit', type: 'usize' }]],
    ['c', 'const char *read(const char *value, int limit)', 'const char *', [{ name: 'value', type: 'const char *' }, { name: 'limit', type: 'int' }]],
    ['cpp', 'std::string read(const std::string &value, int limit)', 'std::string', [{ name: 'value', type: 'const std::string &' }, { name: 'limit', type: 'int' }]],
    ['csharp', 'public string Read(string value, int limit)', 'string', [{ name: 'value', type: 'string' }, { name: 'limit', type: 'int' }]],
    ['php', 'function read(string $value, int $limit): string', 'string', [{ name: '$value', type: 'string' }, { name: '$limit', type: 'int' }]],
    ['kotlin', 'fun read(value: String, limit: Int): String', 'String', [{ name: 'value', type: 'String' }, { name: 'limit', type: 'Int' }]],
    ['swift', 'func read(_ value: String, limit: Int) -> String', 'String', [{ name: 'value', type: 'String' }, { name: 'limit', type: 'Int' }]],
    ['lua', 'function read(value, limit)', undefined, [{ name: 'value' }, { name: 'limit' }]],
  ]) {
    const document = describeSymbolHover({ model: model(language), position: { lineNumber: 1, column: 2 }, serverResult: { contents: { language, value: signature } } })
    assert.equal(document.symbol.category, '函数', signature)
    assert.equal(document.symbol.returnType, returnType, signature)
    assert.deepEqual(document.symbol.parameters, parameters, signature)
    assert.equal(document.symbol.purpose, undefined)
  }
})

test('semantic-only symbols retain verified classifications without inventing type, documentation or translations', () => {
  for (const contents of [undefined, null, [], '']) {
    const result = describeSymbolHover({ model: model('rust'), position: { lineNumber: 1, column: 2 },
      serverResult: { contents }, semanticToken: { type: 'variable', modifiers: ['readonly'] } })
    assert.equal(result.symbol.name, 'read')
    assert.equal(result.symbol.category, '只读变量')
    assert.equal(result.symbol.type, undefined)
    assert.equal(result.symbol.purpose, undefined)
    assert.equal(result.documentation_translation, undefined)
    assert.equal(result.source, '语言服务语义信息')
  }
  assert.equal(describeSymbolHover({ model: model('rust'), position: { lineNumber: 1, column: 2 }, semanticToken: { type: 'vendor-binding' } }), null)
  const staleWord = { ...model('rust'), getValue: () => 'other' }
  assert.equal(describeSymbolHover({ model: staleWord, position: { lineNumber: 1, column: 2 }, semanticToken: { type: 'function' } }), null)
})

test('natural-language paragraphs and later code examples cannot masquerade as newly supported signatures', () => {
  for (const language of ['c', 'cpp', 'csharp', 'php', 'kotlin', 'swift']) {
    const response = { contents: { kind: 'markdown', value: 'Reads result\n\n```' + language + '\nint read()\n```' } }
    const document = describeSymbolHover({ model: model(language), position: { lineNumber: 1, column: 2 }, serverResult: response })
    assert.equal(document.symbol.type, undefined)
    assert.equal(document.symbol.returnType, undefined)
    assert.equal(document.symbol.category, undefined)
    assert.equal(document.symbol.parameters, undefined)
    assert.equal(document.signature, undefined)
    assert.equal(document.symbol.purpose, undefined)
    assert.ok(document.originalSections.some(section => section.value.includes('Reads result')))
  }
  for (const [language, signature] of [['c', 'int read(int)'], ['go', 'func read(string) string'], ['csharp', 'int Read(int)'], ['rust', 'fn read(value)']]) {
    const document = describeSymbolHover({ model: model(language), position: { lineNumber: 1, column: 2 }, serverResult: { contents: { language, value: signature } } })
    assert.equal(document.symbol.parameters, undefined, 'a type-only or incomplete parameter cannot become a parameter name: ' + signature)
  }
})

test('qualified C# declarations identify type members as methods while preserving their explicit types', () => {
  const document = describeSymbolHover({ model: model('csharp', 'InspectSession'), position: { lineNumber: 1, column: 2 },
    serverResult: { contents: { language: 'csharp', value: 'public Task<string> SessionService.InspectSession(string userId, int limit)' } } })
  assert.equal(document.symbol.category, '方法')
  assert.equal(document.symbol.returnType, 'Task<string>')
  assert.deepEqual(document.symbol.parameters, [{ name: 'userId', type: 'string' }, { name: 'limit', type: 'int' }])
})

test('real Pyright uppercase bindings use constant labels and retain dictionary unknown types', () => {
  const receipt = { kind: 'markdown', value: '```python\n(constant) SCHEDULES: dict[str, Unknown]\n```' }
  const result = describeSymbolHover({ model: model('python', 'SCHEDULES'), position: { lineNumber: 1, column: 2 },
    serverResult: { contents: receipt } })
  assert.equal(result.symbol.category, '变量')
  assert.equal(result.symbol.type, 'dict[str, Unknown]')
  assert.equal(result.signature.value, '(constant) SCHEDULES: dict[str, Unknown]')
  assert.equal(result.symbol.purpose, undefined)
  assert.deepEqual(result.sections.at(-1), receipt)
})
