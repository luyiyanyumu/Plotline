import assert from 'node:assert/strict'
import test from 'node:test'
import { createInlineCompletionController, INLINE_COMPLETION_LIMITS } from '../src/lib/inlineCompletion.js'

const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no }); return { promise, resolve, reject } }
const flush = async () => { for (let count = 0; count < 8; count++) await Promise.resolve() }

function fixture(options = {}) {
  const listeners = new Map(), timers = new Map(), statuses = [], requests = [], triggers = []
  let clock = 1000, sequence = 0, provider, registrationDisposed = false
  const model = { text: 'def sample():\n    ', version: 1, uri: { toString: () => 'file:///fixture.py' },
    getValue() { return this.text }, getVersionId() { return this.version }, getLanguageId() { return 'python' }, isDisposed() { return false } }
  const editor = { model, position: { lineNumber: 2, column: 5 }, focus: true,
    selection: { startLineNumber: 2, startColumn: 5, endLineNumber: 2, endColumn: 5 },
    getModel() { return this.model }, getPosition() { return this.position }, getSelection() { return this.selection },
    getSelections() { return [this.selection] }, hasTextFocus() { return this.focus },
    updateOptions(value) { this.options = value }, trigger(source, command) { triggers.push(command) },
    executeEdits() { throw new Error('the provider must never apply edits or save files') },
  }
  const eventNames = ['onDidChangeModelContent', 'onDidChangeModel', 'onDidChangeCursorPosition', 'onDidChangeCursorSelection',
    'onDidBlurEditorText', 'onDidFocusEditorText', 'onDidCompositionStart', 'onDidCompositionEnd', 'onKeyDown']
  for (const name of eventNames) editor[name] = callback => {
    if (!listeners.has(name)) listeners.set(name, new Set())
    listeners.get(name).add(callback)
    return { dispose: () => listeners.get(name).delete(callback) }
  }
  class Range { constructor(startLineNumber, startColumn, endLineNumber, endColumn) { Object.assign(this, { startLineNumber, startColumn, endLineNumber, endColumn }) } }
  const monaco = { Range, KeyCode: { Escape: 9 }, languages: {
    InlineCompletionTriggerKind: { Automatic: 0, Explicit: 1 },
    registerInlineCompletionsProvider(selector, value) { assert.equal(selector, '*'); provider = value; return { dispose() { registrationDisposed = true } } },
  } }
  const context = { enabled: true, readonly: false, projectId: 'p', sessionId: 's', tree: 'main', path: 'fixture.py', language: 'python', modelContext: 'revision-1',
    request: async (payload, { signal }) => { requests.push({ payload, signal }); return options.request ? options.request(payload, signal) : { text: 'return 42\n' } } }
  const controller = createInlineCompletionController({ monaco, editor, getContext: () => context, onStatus: value => statuses.push(value),
    schedule: (callback, delay) => { timers.set(++sequence, { callback, at: clock + delay }); return sequence },
    unschedule: id => timers.delete(id), now: () => clock, ...options.controller })
  const emit = (name, event) => { for (const callback of [...(listeners.get(name) || [])]) callback(event) }
  const tick = async milliseconds => { clock += milliseconds; for (const [id, timer] of [...timers]) if (timer.at <= clock) { timers.delete(id); timer.callback() }; await flush() }
  const provide = (kind = 0, token) => provider.provideInlineCompletions(editor.model, editor.position, { triggerKind: kind }, token)
  const change = (text, position = editor.position) => {
    editor.model.text = text; editor.model.version++; editor.position = position
    editor.selection = { startLineNumber: position.lineNumber, startColumn: position.column, endLineNumber: position.lineNumber, endColumn: position.column }
    emit('onDidChangeModelContent')
  }
  return { controller, context, model, editor, provide, emit, tick, change, requests, statuses, triggers, listeners, timers,
    registrationDisposed: () => registrationDisposed }
}

function token() {
  const callbacks = new Set()
  return { isCancellationRequested: false, onCancellationRequested(callback) { callbacks.add(callback); return { dispose: () => callbacks.delete(callback) } },
    cancel() { this.isCancellationRequested = true; for (const callback of callbacks) callback() } }
}

test('automatic completions debounce 700ms and produce multiline ghost text without edits', async () => {
  const f = fixture()
  const before = f.model.text
  const pending = f.provide()
  await f.tick(699)
  assert.equal(f.requests.length, 0)
  await f.tick(1)
  const result = await pending
  assert.equal(f.requests.length, 1)
  assert.equal(result.items[0].insertText, 'return 42\n')
  assert.deepEqual({ ...result.items[0].range }, { startLineNumber: 2, startColumn: 5, endLineNumber: 2, endColumn: 5 })
  assert.equal(f.model.text, before)
  assert.equal(f.statuses.at(-1).state, 'ready')
  assert.equal(typeof f.requests[0].payload.document_version, 'number')
  assert.equal(f.requests[0].payload.prefix, before)
  assert.equal(f.editor.options.inlineSuggest.suppressSuggestions, false)
  f.controller.dispose()
})

test('typing, moving the cursor, switching files and changing model context discard stale responses', async () => {
  for (const action of ['typing', 'cursor', 'file', 'model-context']) {
    const response = deferred(), f = fixture({ request: () => response.promise })
    const pending = f.provide(1)
    await flush()
    assert.equal(f.requests.length, 1)
    if (action === 'typing') f.change('new draft', { lineNumber: 1, column: 10 })
    if (action === 'cursor') { f.editor.position = { lineNumber: 1, column: 1 }; f.emit('onDidChangeCursorPosition') }
    if (action === 'file') { f.context.path = 'another.py'; f.controller.refresh() }
    if (action === 'model-context') { f.context.modelContext = 'revision-2'; f.controller.refresh() }
    assert.equal(f.requests[0].signal.aborted, true)
    response.resolve({ text: 'stale suggestion' })
    assert.equal(await pending, null)
    assert.notEqual(f.statuses.at(-1).state, 'ready')
    f.controller.dispose()
  }
})

test('readonly, disabled, selection, IME and unfocused editors never request AI', async () => {
  for (const reason of ['readonly', 'disabled', 'selection', 'composition', 'blur']) {
    const f = fixture()
    if (reason === 'readonly') f.context.readonly = true
    if (reason === 'disabled') f.context.enabled = false
    if (reason === 'selection') f.editor.selection.endColumn++
    if (reason === 'composition') f.emit('onDidCompositionStart')
    if (reason === 'blur') f.editor.focus = false
    f.controller.refresh()
    assert.equal(await f.provide(1), null)
    f.controller.trigger()
    assert.equal(f.requests.length, 0)
    assert.equal(f.triggers.includes('editor.action.inlineSuggest.trigger'), false)
    f.controller.dispose()
  }
})

test('selection, IME, blur and readonly transitions immediately cancel an in-flight request', async () => {
  for (const action of ['selection', 'composition', 'blur', 'readonly']) {
    const response = deferred(), f = fixture({ request: () => response.promise })
    const pending = f.provide(1)
    await flush()
    if (action === 'selection') { f.editor.selection.endColumn++; f.emit('onDidChangeCursorSelection') }
    if (action === 'composition') f.emit('onDidCompositionStart')
    if (action === 'blur') { f.editor.focus = false; f.emit('onDidBlurEditorText') }
    if (action === 'readonly') { f.context.readonly = true; f.controller.refresh() }
    assert.equal(f.requests[0].signal.aborted, true)
    assert.equal(await pending, null, 'an uncooperative late network response does not keep the provider pending')
    response.resolve({ text: 'late' })
    f.controller.dispose()
  }
})

test('Esc and Monaco cancellation stop debounce without consuming ordinary language shortcuts', async () => {
  const f = fixture()
  let pending = f.provide()
  f.emit('onKeyDown', { keyCode: 9, preventDefault() { throw new Error('must not steal keybinding') } })
  assert.equal(await pending, null)
  assert.equal(f.timers.size, 0)
  const cancellation = token()
  pending = f.provide(0, cancellation)
  cancellation.cancel()
  assert.equal(await pending, null)
  await f.tick(1000)
  assert.equal(f.requests.length, 0)
  f.controller.dispose()
})

test('identical concurrent requests share a request until all consumers cancel', async () => {
  const response = deferred(), f = fixture({ request: () => response.promise })
  const first = token(), second = token()
  const a = f.provide(1, first), b = f.provide(1, second)
  await flush()
  assert.equal(f.requests.length, 1)
  first.cancel()
  assert.equal(f.requests[0].signal.aborted, false)
  response.resolve({ text: 'one shared suggestion' })
  assert.equal(await a, null)
  assert.equal((await b).items[0].insertText, 'one shared suggestion')
  f.controller.dispose()
})

test('short TTL caching reuses matching code and isolates model, project and session context', async () => {
  const f = fixture()
  await f.provide(1)
  await f.provide(1)
  assert.equal(f.requests.length, 1)
  assert.equal(f.statuses.at(-1).cached, true)
  for (const field of ['modelContext', 'projectId', 'sessionId']) {
    f.context[field] += '-changed'; f.controller.refresh(); await f.provide(1)
  }
  assert.equal(f.requests.length, 4)
  await f.tick(15001)
  await f.provide(1)
  assert.equal(f.requests.length, 5)
  f.controller.dispose()
})

test('LRU cache size is bounded and errors cool down without retries', async () => {
  let failing = false
  const f = fixture({ controller: { maxCacheEntries: 2 }, request: () => {
    if (failing) throw Object.assign(new Error('private provider detail'), { status: 503 })
    return { text: 'suggestion' }
  } })
  for (const text of ['one', 'two', 'three', 'one']) { f.change(text, { lineNumber: 1, column: 4 }); await f.provide(1) }
  assert.equal(f.requests.length, 4, 'oldest code context was evicted')
  failing = true
  f.change('failed', { lineNumber: 1, column: 7 })
  assert.equal(await f.provide(1), null)
  assert.equal(await f.provide(1), null)
  assert.equal(f.requests.length, 5)
  assert.deepEqual(f.statuses.at(-1), { state: 'cooldown', reason: 'unavailable' })
  assert.equal(JSON.stringify(f.statuses).includes('private provider detail'), false)
  failing = false
  await f.tick(15001)
  assert.equal((await f.provide(1)).items[0].insertText, 'suggestion')
  assert.equal(f.requests.length, 6)
  f.controller.dispose()
})

test('large models use bounded ranges and Unicode clipping never creates edge surrogates', async () => {
  const source = 'x'.repeat(20000) + '😀' + 'y'.repeat(5999) + 'z'.repeat(1999) + '😀tail'
  const f = fixture({ request: () => ({ text: 'x'.repeat(1999) + '😀' }) })
  f.model.text = source
  f.editor.position = { lineNumber: 1, column: 26002 }
  f.editor.selection = { startLineNumber: 1, startColumn: 26002, endLineNumber: 1, endColumn: 26002 }
  f.model.getValue = () => { throw new Error('must not copy the whole large file') }
  f.model.getOffsetAt = position => position.column - 1
  f.model.getPositionAt = offset => ({ lineNumber: 1, column: offset + 1 })
  f.model.getValueLength = () => source.length
  f.model.getValueInRange = range => source.slice(range.startColumn - 1, range.endColumn - 1)
  const result = await f.provide(1)
  const { prefix, suffix } = f.requests[0].payload
  assert.ok(prefix.length <= INLINE_COMPLETION_LIMITS.prefix && suffix.length <= INLINE_COMPLETION_LIMITS.suffix)
  for (const value of [prefix, suffix, result.items[0].insertText]) {
    assert.doesNotMatch(value, /^[\uDC00-\uDFFF]|[\uD800-\uDBFF]$/)
  }
  assert.equal(result.items[0].insertText.length, 1999)
  f.controller.dispose()
})

test('dispose aborts requests, clears timers and releases registrations without editing the buffer', async () => {
  const response = deferred(), f = fixture({ request: () => response.promise })
  const pending = f.provide(1)
  await flush()
  f.controller.dispose()
  assert.equal(f.requests[0].signal.aborted, true)
  assert.equal(await pending, null)
  assert.equal(f.registrationDisposed(), true)
  assert.equal([...f.listeners.values()].reduce((count, rows) => count + rows.size, 0), 0)
  const count = f.statuses.length
  response.resolve({ text: 'must never show' })
  await flush()
  assert.equal(f.statuses.length, count)
  assert.equal(await f.provide(1), null)
})

test('HTTP 200 failure reasons cool down across typing and a new model revision recovers immediately', async () => {
  for (const reason of ['provider_unavailable', 'timeout', 'busy', 'rate_limited', 'readonly', 'secret_file', 'session_unavailable']) {
    let failed = true
    const f = fixture({ request: () => failed ? { text: '', reason } : { text: 'recovered suggestion' } })
    assert.equal(await f.provide(1), null)
    assert.deepEqual(f.statuses.at(-1), { state: 'cooldown', reason })
    f.change('different source', { lineNumber: 1, column: 17 })
    assert.equal(await f.provide(1), null)
    assert.equal(f.requests.length, 1, reason + ' must not be retried for each keystroke')
    failed = false
    f.context.modelContext = 'new-model-revision'
    f.controller.refresh()
    assert.equal((await f.provide(1)).items[0].insertText, 'recovered suggestion')
    assert.equal(f.requests.length, 2)
    f.controller.dispose()
  }
})

test('normal no-suggestion responses and cancelled responses do not cool down a new context', async () => {
  for (const reason of ['no_suggestion', 'empty_context', 'cancelled']) {
    const f = fixture({ request: () => ({ text: '', reason }) })
    await f.provide(1)
    assert.notEqual(f.statuses.at(-1).state, 'cooldown')
    f.change('new source', { lineNumber: 1, column: 11 })
    await f.provide(1)
    assert.equal(f.requests.length, 2)
    f.controller.dispose()
  }
})

test('blur and cleanup never invoke the native hide action that restores editor focus', () => {
  const f = fixture()
  const trigger = f.editor.trigger.bind(f.editor)
  f.editor.trigger = (source, command) => {
    if (command === 'editor.action.inlineSuggest.hide') f.editor.focus = true
    trigger(source, command)
  }
  f.editor.focus = false
  f.emit('onDidBlurEditorText')
  assert.equal(f.editor.focus, false, 'clicking another control must not focus the editor again')
  assert.equal(f.editor.options.inlineSuggest.enabled, false)
  f.editor.focus = true
  f.emit('onDidFocusEditorText')
  assert.equal(f.editor.options.inlineSuggest.enabled, true)
  f.emit('onDidCompositionStart')
  assert.equal(f.editor.options.inlineSuggest.enabled, false)
  f.emit('onDidCompositionEnd')
  assert.equal(f.editor.options.inlineSuggest.enabled, true)
  f.controller.dispose()
  assert.equal(f.editor.options.inlineSuggest.enabled, false)
  assert.equal(f.triggers.includes('editor.action.inlineSuggest.hide'), false)
})
