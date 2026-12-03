import assert from 'node:assert/strict'
import test from 'node:test'
import { getTokenHover, getJavaTokenTarget, rememberSemanticTokens, clearSemanticTokens, registerTokenHoverSource, registerTokenBusinessSource, installTokenHoverProvider, resolveTokenHover } from '../src/lib/tokenHover.js'
import { createBusinessMeaningSource, appendBusinessMeaning } from '../src/lib/businessMeaning.js'
import { compactSymbolHover } from '../src/lib/compactSymbolHover.js'
import { buildFullSymbolDocumentation } from '../src/lib/fullSymbolDocumentation.js'

function model(text, language = 'java') {
  return { text, version: 1, disposed: false,
    getValue() { return this.text }, getLanguageId() { return language }, getVersionId() { return this.version },
    isDisposed() { return this.disposed }, set(text) { this.text = text; this.version++ },
  }
}
const value = hover => hover?.sections.map(section => section.value).join('\n') || ''
const pos = (column = 1, lineNumber = 1) => ({ lineNumber, column })
function provider() {
  const registrations = []
  const monaco = { languages: { registerHoverProvider(language, instance) {
    registrations.push({ language, instance }); return { dispose() {} }
  } } }
  installTokenHoverProvider(monaco); installTokenHoverProvider(monaco)
  assert.equal(registrations.length, 1)
  assert.equal(registrations[0].language, '*')
  return registrations[0].instance
}

test('Java words have a local hover and precise ranges, without altering other languages', () => {
  const file = model('public class Example {}\r\n  private int count;')
  assert.match(value(getTokenHover(file, pos(3))), /修饰符/)
  const field = getTokenHover(file, pos(5, 2))
  assert.equal(field.range.startLineNumber, 2)
  assert.equal(field.range.startColumn, 3)
  assert.equal(field.range.endColumn, 10)
  assert.equal(getTokenHover(model('public', 'python'), pos()), null)
  assert.equal(getTokenHover(file, pos(7)), null, 'Whitespace must not explain the previous word')
})

test('current semantic tokens classify references and modifiers; edits and disposal invalidate them', () => {
  const file = model('item'), owner = {}
  const legend = { tokenTypes: ['interface'], tokenModifiers: ['public'] }
  rememberSemanticTokens(file, { data: Uint32Array.of(0, 0, 4, 0, 1) }, legend, owner)
  assert.match(value(getTokenHover(file, pos(2))), /接口/)
  file.set('other')
  assert.doesNotMatch(value(getTokenHover(file, pos(2))), /\*\*接口\*\*/)
  rememberSemanticTokens(file, { data: Uint32Array.of(0, 0, 5, 0, 1) }, legend, owner)
  clearSemanticTokens(owner, file)
  assert.match(value(getTokenHover(file, pos(2))), /标识符/)
  rememberSemanticTokens(file, { data: Uint32Array.of(0, 0, 5, 0, 0) }, legend, owner)
  clearSemanticTokens(owner)
  assert.match(value(getTokenHover(file, pos(2))), /标识符/)
  file.disposed = true
  assert.equal(getTokenHover(file, pos()), null)
})

test('validated current semantic tokens enrich all LSP languages and disappear after document changes', () => {
  for (const language of ['python', 'typescript', 'javascript', 'go', 'rust', 'c', 'cpp']) {
    const file = { ...model('read', language), getWordAtPosition: () => ({ word: 'read', startColumn: 1, endColumn: 5 }) }
    const owner = {}, response = { contents: '读取已提供的内容。' }
    rememberSemanticTokens(file, { data: [0, 0, 4, 0, 1] }, { tokenTypes: ['function'], tokenModifiers: ['async'] }, owner)
    const current = getTokenHover(file, pos(2), response)
    assert.equal(current.symbol.category, '函数')
    assert.deepEqual(current.symbol.attributes, ['异步'])
    file.set('newer')
    assert.equal(getTokenHover(file, pos(2), response).symbol.category, undefined)
    clearSemanticTokens(owner)
  }
})

test('pending Java translation keeps original purpose honest until a ready translated result arrives', () => {
  const file = model('class C { /** Returns the supplied value. */ String read() {} }')
  const position = pos(file.text.indexOf('read()') + 1)
  const pending = getTokenHover(file, position, { contents: 'Returns the supplied value.',
    documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'pending' } })
  assert.match(value(pending), /正在翻译中文说明/)
  assert.doesNotMatch(value(pending), /模型中文翻译|模型翻译，/)
  assert.doesNotMatch(value(pending), /Returns the supplied value/)
  assert.ok(pending.originalSections.some(section => section.value.includes('Returns the supplied value')))
  assert.match(pending.tokenSection.value, /返回类型.*String/s)
  const ready = getTokenHover(file, position, { contents: '返回传入的值。',
    documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' } })
  assert.match(ready.tokenSection.value, /返回传入的值/)
  assert.doesNotMatch(ready.tokenSection.value, /Returns the supplied value/)
})

test('Spring annotation keeps Chinese facts and project meaning while complete English receipts remain opt-in', () => {
  const file = model('@RequestMapping("/employees")')
  const signature = '@Target({ElementType.TYPE, ElementType.METHOD})\npublic @interface org.springframework.web.bind.annotation.RequestMapping'
  const english = 'Annotation for mapping web requests onto methods in request-handling classes.\n\nSee [Spring MVC](https://docs.spring.io/spring-framework/reference/web/webmvc.html).'
  const contents = [{ language: 'java', value: signature }, { kind: 'markdown', value: english }]
  const pending = getTokenHover(file, pos(4), { contents,
    documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'pending' } })
  const enriched = appendBusinessMeaning(pending, {
    entity: { id: 'employee-api', name: 'RequestMapping' },
    business: { status: 'current', source: 'human', business_meaning: '员工接口的统一路径入口。' },
  })
  assert.match(value(enriched), /注解/)
  assert.match(value(enriched), /员工接口的统一路径入口/)
  assert.match(value(enriched), /正在翻译中文说明/)
  assert.match(value(enriched), /public @interface/)
  assert.doesNotMatch(value(enriched), /Annotation for mapping web requests/)
  assert.ok(enriched.originalSections.some(section => section.value === english))
  assert.equal(enriched.businessBaseSections, pending.sections)
  const translated = getTokenHover(file, pos(4), {
    contents: [contents[0], { kind: 'markdown', value: '将 Web 请求映射到处理类或方法。\n\n支持 Spring MVC 和 Spring WebFlux。' }],
    documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' },
    _code_agent_original: { contents },
  })
  assert.match(value(translated), /将 Web 请求映射/)
  assert.doesNotMatch(value(translated), /正在翻译中文说明/)
  assert.deepEqual(translated.originalSections, [{ kind: 'code', language: 'java', value: signature }, contents[1]])
})

test('separate models and owners never share semantic classifications', () => {
  const first = model('Thing'), second = model('Thing'), one = {}, two = {}
  const legend = { tokenTypes: ['class', 'interface'], tokenModifiers: [] }
  rememberSemanticTokens(first, { data: [0, 0, 5, 0, 0] }, legend, one)
  rememberSemanticTokens(second, { data: [0, 0, 5, 1, 0] }, legend, two)
  assert.match(value(getTokenHover(first, pos(2))), /\*\*类\*\*/)
  assert.match(value(getTokenHover(second, pos(2))), /接口/)
  clearSemanticTokens(one)
  assert.match(value(getTokenHover(first, pos(2))), /标识符/)
  assert.match(value(getTokenHover(second, pos(2))), /接口/)
  clearSemanticTokens(two)
})

test('Java classification precedes original typed documentation and retains safe rendering', () => {
  const file = model('@RequestParam(required = false) Long categoryId')
  const contents = [{ language: 'java', value: 'org.springframework.web.bind.annotation.RequestParam' },
    { kind: 'markdown', value: 'Source: *spring-web-6.2.19.jar*\n\n[run](command:evil)' },
    { kind: 'plaintext', value: '**literal**' }]
  const hover = getTokenHover(file, pos(4), { contents })
  assert.match(hover.sections[0].value, /注解/)
  assert.deepEqual(hover.originalSections, [{ kind: 'code', language: 'java', value: contents[0].value }, contents[1], contents[2]])
  assert.ok(hover.sections.some(section => section.kind === 'code' && section.value === contents[0].value))
  assert.match(value(hover), /来源：.*spring-web-6.2.19.jar/)
  assert.ok(hover.contents.every(section => section.isTrusted === false && section.supportHtml === false))
  assert.equal(hover.source, 'Java 语法与语言服务')
})

test('GetMapping purpose is prepended to the original language signature and JAR source', () => {
  const file = model('import org.springframework.web.bind.annotation.GetMapping;')
  const contents = [{ language: 'java', value: 'org.springframework.web.bind.annotation.GetMapping' },
    { kind: 'markdown', value: 'Source: *spring-web-6.2.19.jar*' }]
  const hover = getTokenHover(file, pos(file.text.indexOf('GetMapping') + 1), { contents })
  assert.match(hover.sections[0].value, /\*\*作用：\*\*.*HTTP.*GET/)
  assert.deepEqual(hover.originalSections, [{ kind: 'code', language: 'java', value: contents[0].value }, contents[1]])
  assert.deepEqual(hover.sections.slice(-2), [{ kind: 'code', language: 'java', value: contents[0].value }, { kind: 'markdown', value: '来源：*spring-web-6.2.19.jar*' }])
  assert.ok(hover.contents.every(section => section.isTrusted === false && section.supportHtml === false))
})

test('Java import hover and full documentation use qualified identity even when JDT has no hover', () => {
  const path = 'org.apache.http.entity.StringEntity'
  const file = model(`import ${path};`)
  const position = pos(file.text.indexOf('StringEntity') + 1)
  const offline = getTokenHover(file, position)
  const compact = compactSymbolHover(offline).contents[0].value
  assert.match(compact, /把字符串封装为可重复读取的 HTTP 消息体/)
  assert.match(compact, /导入路径.*org\.apache\.http\.entity\.StringEntity/)
  assert.doesNotMatch(compact, /语义尚未解析/)
  const full = buildFullSymbolDocumentation(offline)
  assert.ok(full.metadata.some(item => item.label === '导入路径' && item.value === path))
  assert.ok(full.links.some(link => link.href.endsWith('/org/apache/http/entity/StringEntity.html')))

  const original = 'An HTTP entity backed by a string.'
  const connected = getTokenHover(file, position, { contents: [{ language: 'java', value: path }, original] })
  assert.equal(connected.symbol.purpose, offline.symbol.purpose, 'English documentation does not replace a Chinese fallback')
  assert.ok(buildFullSymbolDocumentation(connected, { original: true }).sections.some(section => section.value === original))

  const localized = getTokenHover(file, position, {
    contents: [{ language: 'java', value: path }, '使用指定的媒体类型构造 HTTP 实体。'],
    documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' },
    _code_agent_original: { contents: [{ language: 'java', value: path }, original] },
  })
  assert.match(compactSymbolHover(localized).contents[0].value, /使用指定的媒体类型构造 HTTP 实体/)
  assert.doesNotMatch(compactSymbolHover(localized).contents[0].value, /Apache HttpCore/)
  assert.ok(buildFullSymbolDocumentation(localized, { original: true }).sections.some(section => section.value === original))

  file.set('import example.entity.StringEntity;')
  const custom = getTokenHover(file, pos(file.text.indexOf('StringEntity') + 1))
  assert.equal(custom.symbol.type, 'example.entity.StringEntity')
  assert.doesNotMatch(value(custom), /Apache HttpCore/)
  const documented = getTokenHover(file, pos(file.text.indexOf('StringEntity') + 1), { contents: '将字符串转成项目自定义消息。' })
  assert.equal(documented.symbol.purpose, '将字符串转成项目自定义消息。')
})

test('arbitrary Java dependencies show Chinese summaries and exact full originals from the resolved JDT version', () => {
  const path = 'org.example.library.DocumentReader'
  const file = model(`import ${path};`)
  const position = pos(file.text.indexOf('DocumentReader') + 1)
  const java = { language: 'java', value: path }
  for (const [version, summary, original] of [
    ['1.1', '读取文本格式的文档。', 'Reads documents in text format.'],
    ['2.0', '读取带压缩内容的文档。', 'Reads documents with compressed contents.'],
  ]) {
    const source = `Source: *example-library-${version}.jar*`
    const translated = { kind: 'markdown', value: `Package documentation follows.\n\n${summary}\n\n读取后的内容可以按段遍历。` }
    const english = { kind: 'markdown', value: `${original}\n\nThe resulting content can be iterated by paragraph.` }
    const receipt = {
      contents: [java, { kind: 'markdown', value: source }, translated],
      documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' },
      _code_agent_original: { contents: [java, { kind: 'markdown', value: source }, english] },
    }
    const hover = getTokenHover(file, position, receipt)
    const compact = compactSymbolHover(hover).contents[0].value
    assert.equal(hover.symbol.purpose, summary)
    assert.ok(compact.includes(summary))
    assert.doesNotMatch(compact, /Package documentation|可以按段遍历/)
    const full = buildFullSymbolDocumentation(hover)
    assert.equal(full.originalAvailable, true)
    assert.ok(full.sections.some(section => section.value.includes('读取后的内容可以按段遍历。')))
    assert.ok(full.provenance.some(row => row.value.includes(`example-library-${version}.jar`)))
    const originalRows = buildFullSymbolDocumentation(hover, { original: true }).sections
    assert.deepEqual(originalRows.map(section => section.value), [path, source, english.value])
  }
})

test('translated Set.of hover labels model provenance and preserves its complete signature, examples and range', () => {
  const text = 'Set<String> result = Set.of("a", "b", "c", "d", "e", "f", "g", "h", "i");'
  const file = model(text), position = pos(text.indexOf('of(') + 1)
  const signature = 'public static Set<String> java.util.Set.of(String e1, String e2, String e3, String e4, String e5, String e6, String e7, String e8, String e9)'
  const example = 'Set<String> result = Set.of("a", "b", "c", "d", "e", "f", "g", "h", "i");'
  const documentation = '返回包含九个元素的不可修改集合。\n\n参数 `e1` 到 `e9` 是集合元素，返回类型为 `Set<String>`。\n\n```java\n' + example + '\n```'
  const contents = [{ language: 'java', value: signature }, { kind: 'markdown', value: documentation }]
  const server = { contents, documentation_translation: { language: 'zh-CN', source: 'configured-model' } }
  const snapshot = JSON.stringify(server)
  const hover = getTokenHover(file, position, server)
  assert.match(hover.tokenSection.value, /作用：\*\* 返回包含九个元素的不可修改集合/)
  assert.match(value(hover), /文档中文翻译：.*模型翻译/)
  assert.deepEqual(hover.sections.slice(-2), [{ kind: 'code', language: 'java', value: signature }, contents[1]])
  assert.equal(hover.range.startColumn, position.column)
  assert.equal(hover.range.endColumn, position.column + 2)
  assert.deepEqual(hover.documentationTranslation, server.documentation_translation)
  assert.equal(JSON.stringify(server), snapshot, 'the shared hover renderer must not rewrite server evidence')
  assert.ok(hover.contents.every(section => section.isTrusted === false && section.supportHtml === false))
  assert.ok(hover.contents.at(-1).value.includes('```java\n' + example + '\n```'))
})

test('Java caret at a verified identifier end retains complete details without requiring an LSP range', () => {
  const text = 'return Objects.requireNonNull(value);', start = text.indexOf('requireNonNull'), word = 'requireNonNull'
  const file = { ...model(text), getWordAtPosition: () => ({ word, startColumn: start + 1, endColumn: start + word.length + 1 }) }
  const position = pos(start + word.length + 1), owner = {}
  rememberSemanticTokens(file, { data: [0, start, word.length, 0, 1] }, { tokenTypes: ['method'], tokenModifiers: ['static'] }, owner)
  const server = { contents: [{ language: 'java', value: 'public static <T> T java.util.Objects.requireNonNull(T obj)' },
    { kind: 'markdown', value: '检查传入对象引用是否为空，非空时返回该引用。' }],
    documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' } }
  const hover = getTokenHover(file, position, server)
  assert.equal(hover.source, 'Java 语法与语言服务')
  assert.match(hover.tokenSection.value, /`requireNonNull` · \*\*方法\*\*/)
  assert.match(hover.tokenSection.value, /作用：.*检查传入对象引用/s)
  assert.match(hover.tokenSection.value, /返回类型：.*<T> T/s)
  assert.match(hover.tokenSection.value, /静态/)
  assert.deepEqual(hover.range, { startLineNumber: 1, startColumn: start + 1, endLineNumber: 1, endColumn: position.column })
  assert.equal(getJavaTokenTarget(file, position, hover).name, word)
  assert.deepEqual(hover.sections.slice(-2), [{ kind: 'code', language: 'java', value: server.contents[0].value }, server.contents[1]])
  clearSemanticTokens(owner)
  const whitespace = { ...model('read next'), getWordAtPosition: () => ({ word: 'read', startColumn: 1, endColumn: 5 }) }
  assert.equal(getTokenHover(whitespace, pos(5)), null)
  const wrongWord = { ...file, getWordAtPosition: () => ({ word: 'wrong', startColumn: start + 1, endColumn: position.column }) }
  assert.equal(getTokenHover(wrongWord, position, server).tokenSection, undefined)
  const eof = { ...model('requireNonNull'), getWordAtPosition: () => ({ word, startColumn: 1, endColumn: word.length + 1 }) }
  assert.match(getTokenHover(eof, pos(word.length + 1), server).tokenSection.value, /返回类型/)
})

test('translation provenance is opt-in for legacy Java responses and is shared by other languages', () => {
  const contents = [{ language: 'java', value: 'Set<String> java.util.Set.of(String e1)' }, { kind: 'markdown', value: 'Returns an unmodifiable set.' }]
  const legacy = getTokenHover(model('Set.of("a");'), pos(5), { contents })
  assert.doesNotMatch(value(legacy), /文档中文翻译/)
  assert.equal(legacy.documentationTranslation, undefined)
  const other = getTokenHover(model('of', 'python'), pos(), { contents,
    documentation_translation: { language: 'zh-CN', source: 'configured-model' } })
  assert.deepEqual(other.originalSections, [{ kind: 'code', language: 'java', value: contents[0].value }, contents[1]])
  assert.doesNotMatch(value(other), /Returns an unmodifiable set|模型翻译，/)
  assert.match(value(other), /尚未翻译/)
  assert.equal(other.documentation_translation.language, 'zh-CN')
  assert.equal(other.documentationTranslation, undefined)
})

test('raw resource method hover reaches the shared function lookup at its declaration without a definition request', async t => {
  const text = ['class DocumentController {', '/** 返回原始文档资源。 */', '@GetMapping("/{id}/raw")',
    'public ResponseEntity<Resource> raw(@PathVariable Long id) throws IOException {',
    '  return service.raw(id);', '}', '}'].join('\r\n')
  const file = model(text), offset = text.indexOf(' raw(') + 1
  const before = text.slice(0, offset).split('\r\n'), position = pos(before.at(-1).length + 1, before.length)
  const owner = {}, calls = []
  rememberSemanticTokens(file, { data: [position.lineNumber - 1, position.column - 1, 3, 0, 3] },
    { tokenTypes: ['method'], tokenModifiers: ['public', 'declaration'] }, owner)
  const languageResult = { contents: [{ language: 'java', value: 'public ResponseEntity<Resource> DocumentController.raw(Long id) throws IOException' },
    { kind: 'markdown', value: '返回原始文档资源。' }] }
  const original = getTokenHover(file, position, languageResult)
  assert.equal(original.tokenSection.kind, 'markdown')
  assert.equal(original.tokenSection.value, original.sections[0].value)
  assert.match(original.tokenSection.value, /^`raw` · \*\*方法\*\*/)
  assert.deepEqual(getJavaTokenTarget(file, position, original).declaration, position)
  const source = createBusinessMeaningSource({ contextForModel: candidate => candidate === file ? {
    projectId: 'p', tree: 'main', path: 'DocumentController.java', uri: 'file:///DocumentController.java',
    textForUri: () => text, client: { ready: true, capabilities: { definitionProvider: true }, definition() { throw new Error('the declaration must not need a definition request') } },
  } : null, targetForModel: getJavaTokenTarget, resolve: async (projectId, payload) => {
    calls.push({ projectId, payload })
    return { entity: { id: 'sym:DocumentController.java#raw', name: 'raw' },
      business: { business_meaning: '按文档编号读取原始文件资源', status: 'unreviewed', source: 'model' } }
  } })
  const businessRegistration = registerTokenBusinessSource(source)
  const languageRegistration = registerTokenHoverSource({ matches: candidate => candidate === file, provide: async () => original })
  t.after(() => { languageRegistration.dispose(); businessRegistration.dispose(); source.dispose(); clearSemanticTokens(owner) })
  const hover = await provider().provideHover(file, position)
  assert.match(value(hover), /功能描述（待确认）.*按文档编号读取原始文件资源/)
  assert.equal(calls.length, 1)
  assert.equal(calls[0].projectId, 'p')
  assert.equal(calls[0].payload.name, 'raw')
  assert.equal(calls[0].payload.line, position.lineNumber)
  assert.equal(calls[0].payload.column, position.column)
  assert.equal(calls[0].payload.text, text)
})

test('Java native hover compacts after business merge and leaves complete source documentation intact', async t => {
  const text = 'class C { /** 保存创建时间方法名。 */ public static final String SET_CREATE_TIME = "setCreateTime"; }'
  const file = model(text), position = pos(text.indexOf('SET_CREATE_TIME') + 1)
  const full = getTokenHover(file, position, {
    contents: [{ language: 'java', value: 'public static final String com.demo.C.SET_CREATE_TIME' },
      { language: 'java', value: 'com' }, { kind: 'markdown', value: '来源：sky-server' }],
    documentation_translation: { language: 'zh-CN', source: 'configured-model', status: 'ready' },
    _code_agent_original: { contents: 'Creation time setter name.' },
  })
  const source = createBusinessMeaningSource({
    contextForModel: candidate => candidate === file ? { projectId: 'hover-compact', tree: 'main', path: 'C.java', uri: 'file:///C.java', textForUri: () => text } : null,
    targetForModel: getJavaTokenTarget,
    resolve: async () => ({ entity: { id: 'constant', name: 'SET_CREATE_TIME' },
      business: { status: 'current', source: 'human', business_meaning: '指定自动填充创建时间时调用的方法。', detail: '完整业务详情保留在展开说明中。' } }),
  })
  const business = registerTokenBusinessSource(source)
  const language = registerTokenHoverSource({ matches: candidate => candidate === file, provide: async () => full })
  t.after(() => { business.dispose(); language.dispose(); source.dispose() })
  const native = await provider().provideHover(file, position)
  const compact = native.contents.map(item => item.value).join('\n')
  assert.match(compact, /SET_CREATE_TIME/)
  assert.ok(native.contents.every(item => item.isTrusted === false && item.supportHtml === false && item.supportThemeIcons === false))
  assert.match(compact, /类常量/)
  assert.match(compact, /指定自动填充创建时间时调用的方法/)
  assert.doesNotMatch(compact, /文档中文翻译|作用依据|识别依据|功能依据|sky-server|(?:^|\n)com(?:\n|$)/)
  assert.equal(native.businessBaseSections, full.sections)
  assert.equal(native.originalSections, full.originalSections)
  assert.equal(native.documentation_translation, full.documentation_translation)
  assert.equal(native._code_agent_original, full._code_agent_original)
  assert.ok(native.sections.some(section => section.value.includes('完整业务详情')))
  assert.ok(native.sections.some(section => section.value.includes('sky-server')))
  assert.ok(native.sections.some(section => section.value === 'com'))
  assert.ok(native.sections.some(section => section.value.includes('文档中文翻译')))
  assert.match(value(full), /识别依据|作用依据/)
})

test('offline Java keyword provider also uses the compact presentation without changing its full lexical explanation', async () => {
  const file = model('public class C {}'), position = pos(2)
  const full = getTokenHover(file, position)
  const native = await provider().provideHover(file, position)
  assert.deepEqual(native.sections, full.sections)
  assert.equal(native.localOnly, true)
  assert.match(native.contents.map(item => item.value).join('\n'), /public|修饰符/)
  assert.doesNotMatch(native.contents.map(item => item.value).join('\n'), /识别依据|作用依据/)
})

test('keywords work offline without contacting registered language sources', async t => {
  const file = model('public class Example {}'), hoverProvider = provider()
  let calls = 0
  const source = registerTokenHoverSource({ matches: () => true, provide() { calls++; throw new Error('offline') } })
  t.after(() => source.dispose())
  assert.match(value(await hoverProvider.provideHover(file, pos(2))), /修饰符/)
  assert.equal(calls, 0)
  assert.match(value(await hoverProvider.provideHover(file, pos(15))), /类/)
  assert.equal(calls, 1)
})

test('in-flight responses cannot describe a replaced draft or a cancelled hover', async t => {
  const file = model('unresolved'), hoverProvider = provider()
  let deliver
  const source = registerTokenHoverSource({ matches: candidate => candidate === file, provide: () => new Promise(resolve => { deliver = resolve }) })
  t.after(() => source.dispose())
  const pending = hoverProvider.provideHover(file, pos(3))
  file.set('changed')
  deliver({ sections: [{ kind: 'plaintext', value: 'STALE' }] })
  assert.equal(await pending, null)
  const token = { isCancellationRequested: false }, cancelled = hoverProvider.provideHover(file, pos(3), token)
  token.isCancellationRequested = true
  deliver(null)
  assert.equal(await cancelled, null)
})

test('one application provider renders non-Java server results and prefers hover-capable sources', async t => {
  const file = { ...model('read', 'python'), getWordAtPosition: () => ({ word: 'read', startColumn: 1, endColumn: 5 }) }
  const calls = []
  const diagnosticsOnly = registerTokenHoverSource({ matches: candidate => candidate === file, priority: 0,
    provide: async () => { calls.push('diagnostics'); return null } })
  const language = registerTokenHoverSource({ matches: candidate => candidate === file, priority: 1,
    provide: async () => { calls.push('language'); return getTokenHover(file, pos(2), {
      contents: [{ language: 'python', value: 'def read() -> str:' }, '读取内容。'],
    }) } })
  t.after(() => { diagnosticsOnly.dispose(); language.dispose() })
  const result = await provider().provideHover(file, pos(2))
  assert.deepEqual(calls, ['language'])
  assert.match(result.contents[0].value, /读取内容/)
  assert.match(result.contents[0].value, /返回类型/)
  assert.ok(result.sections.some(section => section.value === 'def read() -> str:'))
})

test('semantic-only non-Java facts survive unavailable servers and invalidate on edits', async t => {
  const file = { ...model('read', 'rust'), getWordAtPosition: () => ({ word: 'read', startColumn: 1, endColumn: 5 }) }
  const owner = {}, legend = { tokenTypes: ['function'], tokenModifiers: ['async'] }
  rememberSemanticTokens(file, { data: [0, 0, 4, 0, 1] }, legend, owner)
  const offline = registerTokenHoverSource({ matches: candidate => candidate === file,
    provide: async () => { throw new Error('offline') } })
  t.after(() => { clearSemanticTokens(owner); offline.dispose() })
  const result = await provider().provideHover(file, pos(2))
  assert.equal(result.symbol.category, '函数')
  assert.equal(result.symbol.purpose, undefined)
  assert.match(result.contents[0].value, /异步/)
  file.set('next')
  assert.equal(await provider().provideHover(file, pos(2)), null)
})

test('offline full-reader queries share the built-in source and ignore diagnostics-only sources', async t => {
  const file = model('read', 'typescript'), calls = []
  const receipt = { sections: [{ kind: 'markdown', value: '内置工作线程的完整说明。' }] }
  const diagnostics = registerTokenHoverSource({ matches: candidate => candidate === file, priority: -2,
    provide: async () => { calls.push('diagnostics'); return null } })
  const builtin = registerTokenHoverSource({ matches: candidate => candidate === file, priority: -1,
    provide: async () => { calls.push('builtin'); return receipt } })
  t.after(() => { diagnostics.dispose(); builtin.dispose() })
  assert.equal(await resolveTokenHover(file, pos(2)), receipt)
  assert.deepEqual(calls, ['builtin'])
})

test('a language switch invalidates a pending hover even when model text and version remain unchanged', async t => {
  const file = model('read', 'python')
  let deliver
  const source = registerTokenHoverSource({ matches: candidate => candidate === file,
    provide: () => new Promise(resolve => { deliver = resolve }) })
  t.after(() => source.dispose())
  const pending = resolveTokenHover(file, pos(2))
  file.getLanguageId = () => 'typescript'
  deliver({ sections: [{ kind: 'plaintext', value: 'STALE' }] })
  assert.equal(await pending, null)
})

test('empty or failed external documentation queries fall back to the built-in worker once', async t => {
  for (const mode of ['empty', 'error', 'semanticOnly', 'complete']) {
    const file = model('read', 'typescript'), calls = []
    const receipt = { sections: [{ kind: 'markdown', value: '完整文档。' }] }
    const registrations = [
      registerTokenHoverSource({ matches: candidate => candidate === file, priority: 2, provide: async () => {
        calls.push('primary')
        if (mode === 'error') throw new Error('offline')
        return mode === 'complete' ? receipt : mode === 'semanticOnly' ? { semanticOnly: true } : null
      } }),
      registerTokenHoverSource({ matches: candidate => candidate === file, priority: 1, provide: async () => { calls.push('companion'); return null } }),
      registerTokenHoverSource({ matches: candidate => candidate === file, priority: -1, fallback: true,
        provide: async () => { calls.push('builtin'); return receipt } }),
    ]
    t.after(() => registrations.forEach(registration => registration.dispose()))
    assert.equal(await resolveTokenHover(file, pos(2)), receipt)
    assert.deepEqual(calls, mode === 'complete' ? ['primary'] : ['primary', 'builtin'])
  }
})
