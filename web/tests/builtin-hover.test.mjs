import assert from 'node:assert/strict'
import test from 'node:test'
import { builtinHoverReceipt, installBuiltinHoverSources, getBuiltinHover } from '../src/lib/builtinHover.js'
import { resolveTokenHover, registerTokenHoverSource } from '../src/lib/tokenHover.js'
import { documentationTranslationPresentation } from '../src/lib/symbolHoverDocumentation.js'

function defaults(language) {
  return { languageId: language, modeConfiguration: { hovers: true, completionItems: true, diagnostics: true, documentFormattingEdits: true },
    setModeConfiguration(value) { this.modeConfiguration = value } }
}
function model(language = 'typescript') {
  return { version: 1, disposed: false, language, uri: { toString: () => 'file:///fixture.ts' },
    getValue: () => 'count', getLineContent: () => 'count', getWordAtPosition: () => ({ word: 'count', startColumn: 1, endColumn: 6 }),
    getVersionId() { return this.version }, getLanguageId() { return this.language }, isDisposed() { return this.disposed } }
}
const position = { lineNumber: 1, column: 2 }
const rawHover = { contents: [{ value: '```typescript\n(const) count: number\n```' }, { value: 'The current counter value.' }],
  range: { startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 6 } }
function deferred() { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no }); return { promise, resolve, reject } }
function setup(t, { language = 'typescript', createProvider = async () => ({ provideHover: async () => rawHover }), timeoutMs } = {}) {
  const file = model(language), config = defaults(language), monaco = { editor: { getModel: () => file } }
  const installation = installBuiltinHoverSources(monaco, [{ language, kind: 'typescript', defaults: config }], { createProvider, timeoutMs })
  t.after(() => installation.dispose())
  return { file, config, monaco, installation }
}

test('only native hover flags change, installation is idempotent and dispose preserves subsequent unrelated mode changes', t => {
  const configurations = ['typescript', 'javascript', 'css', 'scss', 'less', 'html', 'handlebars', 'razor', 'json'].map(defaults)
  const monaco = {}, registrations = []
  const descriptors = configurations.map(config => ({ language: config.languageId, defaults: config }))
  const installation = installBuiltinHoverSources(monaco, descriptors, { register: source => { registrations.push(source); return { dispose() {} } } })
  t.after(() => installation.dispose())
  assert.equal(installBuiltinHoverSources(monaco, descriptors), installation)
  assert.equal(registrations.length, 1)
  assert.equal(registrations[0].priority, -1)
  for (const config of configurations) assert.deepEqual(config.modeConfiguration,
    { hovers: false, completionItems: true, diagnostics: true, documentFormattingEdits: true })
  configurations[0].modeConfiguration.completionItems = false
  installation.dispose()
  assert.equal(configurations[0].modeConfiguration.completionItems, false)
  assert.ok(configurations.every(config => config.modeConfiguration.hovers === true))
})

test('native adapter receipts preserve documentation and ranges while dropping all trust and execution flags', () => {
  const source = { ...rawHover, contents: [{ value: '[run](command:evil) ![image](https://bad.invalid/i.png)', isTrusted: true, supportHtml: true, baseUri: 'https://bad.invalid/' }] }
  const before = JSON.stringify(source), receipt = builtinHoverReceipt(source)
  assert.deepEqual(receipt.contents, [{ kind: 'markdown', value: source.contents[0].value }])
  assert.deepEqual(receipt.range, { start: { line: 0, character: 0 }, end: { line: 0, character: 5 } })
  assert.equal(JSON.stringify(source), before)
  assert.equal(builtinHoverReceipt(null), null)
  assert.equal(builtinHoverReceipt({ contents: [] }), null)
  assert.equal(builtinHoverReceipt({ contents: [{ value: '说明' }], range: { ...source.range, endColumn: 0 } }).range, undefined)
})

test('offline builtin documents use the shared Chinese projection and retain actual English receipts', async t => {
  let creations = 0, queries = 0
  const h = setup(t, { createProvider: async () => { creations++; return { provideHover: async () => { queries++; return rawHover } } } })
  assert.equal(creations, 0, 'installation must not start workers')
  for (let index = 0; index < 2; index++) {
    const hover = await getBuiltinHover(h.file, position)
    assert.equal(hover.symbol.name, 'count')
    assert.equal(hover.symbol.type, 'number')
    assert.equal(hover.source, '内置语言服务')
    assert.equal(hover.symbol.purpose, undefined)
    assert.equal(documentationTranslationPresentation(hover, { missing: true }).status, 'untranslated')
    assert.equal(documentationTranslationPresentation(hover, { missing: true }).canRetry, false)
    assert.ok(hover.originalSections.some(section => section.value === 'The current counter value.'))
    assert.ok(hover.sections.every(section => !section.value.includes('The current counter value.')))
    assert.ok(hover.contents.every(section => section.isTrusted === false && section.supportHtml === false))
  }
  assert.equal(creations, 1)
  assert.equal(queries, 2)
})

test('development dependencies include lazy hover adapters before a first hover can trigger optimizer reload', async () => {
  const { default: config } = await import('../vite.config.js')
  for (const dependency of [
    'monaco-editor/editor/editor.api',
    'monaco-editor/languages/features/typescript/register',
    'monaco-editor/languages/features/typescript/languageFeatures',
    'monaco-editor/languages/features/common/lspLanguageFeatures',
    'monaco-editor/languages/features/css/workerManager',
    'monaco-editor/languages/features/html/workerManager',
  ]) assert.ok(config.optimizeDeps.include.includes(dependency), dependency)
  assert.equal(new Set(config.optimizeDeps.include).size, config.optimizeDeps.include.length)
  assert.ok(config.optimizeDeps.esbuildOptions.plugins.length, 'keep the version-locked Monaco cancellation fix')
})

test('the composite provider and full-documentation command select an external LSP before builtin workers', async t => {
  let builtinQueries = 0, lspQueries = 0
  const h = setup(t, { createProvider: async () => ({ provideHover: async () => { builtinQueries++; return rawHover } }) })
  const lspDocument = { contents: [{ value: '来自主语言服务。' }], source: 'fixture LSP' }
  const registration = registerTokenHoverSource({ priority: 2, matches: candidate => candidate === h.file,
    provide: async () => { lspQueries++; return lspDocument } })
  t.after(() => registration.dispose())
  assert.equal(await resolveTokenHover(h.file, position), lspDocument)
  assert.equal(lspQueries, 1)
  assert.equal(builtinQueries, 0)
  registration.dispose()
  assert.equal((await resolveTokenHover(h.file, position)).source, '内置语言服务')
  assert.equal(builtinQueries, 1)
})

test('version, language, disposal and model ownership invalidate late worker responses', async t => {
  for (const change of [file => file.version++, file => { file.language = 'javascript' }, file => { file.disposed = true }]) {
    const result = deferred(), queried = deferred()
    const h = setup(t, { createProvider: async () => ({ provideHover: () => { queried.resolve(); return result.promise } }) })
    const pending = getBuiltinHover(h.file, position)
    await queried.promise
    change(h.file); result.resolve(rawHover)
    assert.equal(await pending, null)
  }
  const h = setup(t)
  h.monaco.editor.getModel = () => null
  assert.equal(await getBuiltinHover(h.file, position), null)
})

test('cancellation and deadlines return promptly without reviving late docs or leaking cancellation listeners', async t => {
  const result = deferred(), queried = deferred(), callbacks = new Set()
  const token = { isCancellationRequested: false, onCancellationRequested(callback) { callbacks.add(callback); return { dispose: () => callbacks.delete(callback) } } }
  const h = setup(t, { createProvider: async () => ({ provideHover: () => { queried.resolve(); return result.promise } }) })
  const pending = getBuiltinHover(h.file, position, token)
  await queried.promise
  token.isCancellationRequested = true
  for (const callback of callbacks) callback()
  assert.equal(await pending, null)
  assert.equal(callbacks.size, 0)
  result.resolve(rawHover)
  const slow = setup(t, { timeoutMs: 5, createProvider: async () => ({ provideHover: () => new Promise(() => {}) }) })
  const start = Date.now()
  assert.equal(await getBuiltinHover(slow.file, position), null)
  assert.ok(Date.now() - start < 1000)
})

test('dispose releases owned resources even if lazy worker initialization completes later', async t => {
  const initialized = deferred(), started = deferred()
  let releases = 0, calls = 0
  const h = setup(t, { createProvider: () => { started.resolve(); return initialized.promise } })
  const pending = getBuiltinHover(h.file, position)
  await started.promise
  h.installation.dispose()
  initialized.resolve({ provideHover() { calls++; return rawHover }, dispose() { releases++ } })
  assert.equal(await pending, null)
  assert.equal(releases, 1)
  assert.equal(calls, 0)
})

test('worker initialization failure can retry on a later hover without affecting unrelated language support', async t => {
  let attempts = 0
  const h = setup(t, { createProvider: async () => { if (++attempts === 1) throw new Error('fixture worker failed'); return { provideHover: async () => rawHover } } })
  assert.equal(await getBuiltinHover(h.file, position), null)
  assert.equal((await getBuiltinHover(h.file, position)).symbol.type, 'number')
  assert.equal(attempts, 2)
  assert.equal(await getBuiltinHover(model('python'), position), null)
})
