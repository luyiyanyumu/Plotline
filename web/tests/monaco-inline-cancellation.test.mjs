import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { dirname } from 'node:path'
import test from 'node:test'
import { patchMonacoInlineCancellation, monacoInlineCancellationVitePlugin, monacoInlineCancellationEsbuildPlugin } from '../build/monacoInlineCancellation.mjs'

const path = fileURLToPath(new URL('../node_modules/monaco-editor/esm/vs/editor/contrib/inlineCompletions/browser/controller/inlineCompletionsController.js', import.meta.url))
const source = await readFile(path, 'utf8')
const output = patchMonacoInlineCancellation(source, path)
const start = output.indexOf('/** @description InlineCompletionsController.playAccessibilitySignalAndReadSuggestion */')
const end = output.indexOf('        }));\n        // TODO@hediet', start)
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const callback = new AsyncFunction('store', 'timeout', 'cancelOnDispose', 'waitForState', 'isUndefined', 'isCancellationError', 'toDisposable', 'AccessibilitySignal', output.slice(start, end))
const cancelled = () => Object.assign(new Error('Canceled'), { name: 'Canceled' })

function fixture() {
  const disposables = [], signals = []
  const store = { add(value) { disposables.push(value); return value }, clear() { for (const value of disposables.splice(0)) value.dispose() } }
  const cancelOnDispose = value => {
    const listeners = new Set()
    const token = { isCancellationRequested: false, onCancellationRequested(callback) { listeners.add(callback) } }
    value.add({ dispose() { token.isCancellationRequested = true; for (const callback of listeners) callback() } })
    return token
  }
  const wait = (_value, token) => new Promise((resolve, reject) => token.onCancellationRequested(() => reject(cancelled())))
  const state = { kind: 'ghostText', primaryGhostText: { lineNumber: 1, renderForScreenReader: () => 'actual suggestion' } }
  const controller = { model: { get: () => ({ state: { get: () => state }, textModel: { getLineContent: () => 'line' } }) },
    _suggestWidgetAdapter: { selectedItem: {} }, _accessibilitySignalService: { playSignal: signal => signals.push(signal) }, editor: { getOption: () => false } }
  const run = (timeout = wait, waitForState = () => Promise.resolve()) => callback.call(controller,
    store, timeout, cancelOnDispose, waitForState, value => value === undefined,
    error => error?.name === 'Canceled' && error?.message === 'Canceled', callback => ({ dispose: callback }),
    { inlineSuggestion: 'inline', nextEditSuggestion: 'edit' })
  return { store, signals, run }
}

test('only the pinned Monaco accessibility callback is modified and its MIT attribution remains', () => {
  assert.match(output, /Copyright \(c\) Microsoft Corporation.*MIT License/)
  assert.equal((output.match(/announcementDisposed = false/g) || []).length, 1)
  assert.equal((output.match(/isCancellationError\(error\)/g) || []).length, 1)
  assert.match(output, /announcementDisposed && announcementCancellation\.isCancellationRequested && isCancellationError\(error\)/)
  assert.match(output, /await timeout\(50, announcementCancellation\)/)
  assert.match(output, /await waitForState\([^\n]+announcementCancellation\)/)
  assert.doesNotMatch(output, /unhandledrejection|preventDefault|console\.[a-z]+\s*=/)
})

test('cancelling the local announcement during its first timer settles normally', async () => {
  const f = fixture()
  const pending = f.run()
  f.store.clear()
  await pending
  assert.deepEqual(f.signals, [])
})

test('cancelling the local announcement during waitForState settles normally', async () => {
  const f = fixture()
  let waiting
  const pending = f.run(() => Promise.resolve(), (_state, _predicate, _error, token) => new Promise((resolve, reject) => {
    waiting = true
    token.onCancellationRequested(() => reject(cancelled()))
  }))
  await Promise.resolve()
  assert.equal(waiting, true)
  f.store.clear()
  await pending
  assert.deepEqual(f.signals, [])
})

test('normal accessibility announcements remain enabled', async () => {
  const f = fixture()
  await f.run(() => Promise.resolve())
  assert.deepEqual(f.signals, ['inline'])
})

test('unrelated cancellation and real failures still reject instead of disappearing', async () => {
  const unrelated = cancelled()
  await assert.rejects(fixture().run(() => Promise.reject(unrelated)), error => error === unrelated)
  const f = fixture(), failure = new Error('actual accessibility defect')
  const pending = f.run((_ms, token) => new Promise((resolve, reject) => token.onCancellationRequested(() => reject(failure))))
  f.store.clear()
  await assert.rejects(pending, error => error === failure)
})

test('upstream source changes fail explicitly rather than applying a broad or partial patch', () => {
  assert.throws(() => patchMonacoInlineCancellation(source.replace('timeout(50,', 'timeout(51,')), /source fingerprint changed/)
  assert.throws(() => patchMonacoInlineCancellation(source + '\n// upstream changed'), /Review the narrow cancellation fix/)
})

test('production and dependency-prebuild factories apply exactly the same narrow source change', async () => {
  const vite = monacoInlineCancellationVitePlugin()
  assert.equal(vite.enforce, 'pre')
  assert.equal(vite.transform(source, path).code, output)
  assert.equal(vite.transform('unrelated source', '/workspace/src/other.js'), null)
  let load
  monacoInlineCancellationEsbuildPlugin().setup({ onLoad(options, callback) { assert.equal(options.filter.test(path), true); load = callback } })
  const result = await load({ path })
  assert.equal(result.contents, output)
  assert.equal(result.loader, 'js')
  assert.equal(result.resolveDir, dirname(path))
  assert.equal(await load({ path: '/unrelated/inlineCompletionsController.js' }), undefined)
  assert.equal(await readFile(path, 'utf8'), source, 'the installed dependency is never edited')
})
