// One editor owns its requests and registrations. Suggestions never write files;
// Monaco's native inline-suggest commands accept them into its undoable buffer.
export const INLINE_COMPLETION_LIMITS = Object.freeze({ prefix: 6000, suffix: 2000, suggestion: 2000 })

const emptySelection = selection => Boolean(selection && (typeof selection.isEmpty === 'function'
  ? selection.isEmpty()
  : selection.startLineNumber === selection.endLineNumber && selection.startColumn === selection.endColumn))
const samePosition = (left, right) => left?.lineNumber === right?.lineNumber && left?.column === right?.column
const aborted = () => Object.assign(new Error('Inline completion cancelled'), { name: 'AbortError' })
const safeEdges = value => value.replace(/^[\uDC00-\uDFFF]/, '').replace(/[\uD800-\uDBFF]$/, '')
const FAILURE_REASONS = new Set(['provider_unavailable', 'timeout', 'busy', 'rate_limited', 'readonly', 'secret_file', 'session_unavailable'])

export function createInlineCompletionController({
  monaco, editor, getContext, onStatus = () => {}, debounceMs = 700,
  cacheTtlMs = 15000, errorCooldownMs = 15000, maxCacheEntries = 32,
  schedule = setTimeout, unschedule = clearTimeout, now = Date.now,
}) {
  let disposed = false, composing = false, active = null, lastStatus = '', lastScope = '', lastEnabled
  let cooldownUntil = 0, cooldownReason = 'error'
  const cache = new Map(), disposables = [], requestIds = new WeakMap()
  let requestSequence = 0

  function status(state, reason, cached) {
    const value = { state, ...(reason ? { reason } : {}), ...(cached === undefined ? {} : { cached }) }
    const signature = JSON.stringify(value)
    if (!disposed && signature !== lastStatus) { lastStatus = signature; onStatus(value) }
  }
  function context() { return getContext?.() || {} }
  function requestId(request) {
    if (typeof request !== 'function') return 0
    if (!requestIds.has(request)) requestIds.set(request, ++requestSequence)
    return requestIds.get(request)
  }
  function scope(value) {
    return JSON.stringify([value.projectId, value.sessionId, value.tree || 'main', value.path, value.language,
      value.modelContext || '', requestId(value.request)])
  }
  function eligible(model = editor.getModel?.()) {
    const value = context()
    if (!value.enabled) return { reason: 'disabled', value }
    if (value.readonly) return { reason: 'readonly', value }
    if (typeof value.request !== 'function' || !value.projectId || !value.path || !model || model.isDisposed?.()) return { reason: 'unavailable', value }
    if (model !== editor.getModel?.()) return { reason: 'unavailable', value }
    if (composing) return { reason: 'composition', value }
    if (!editor.hasTextFocus?.()) return { reason: 'blur', value }
    if (!emptySelection(editor.getSelection?.()) || (editor.getSelections?.()?.length || 1) > 1) return { reason: 'selection', value }
    return { value }
  }
  function setEnabled(enabled) {
    if (lastEnabled === enabled) return
    // The native hide command also focuses the currently focused editor. It
    // must not run from blur, readonly or disposal callbacks for an old editor.
    editor.updateOptions?.({ inlineSuggest: { enabled, suppressSuggestions: false, showToolbar: 'onHover', minShowDelay: 0 } })
    lastEnabled = enabled
  }
  function hide() {
    setEnabled(false)
  }
  function cancel(reason = 'cancelled', clearGhost = false) {
    const previous = active
    active = null
    previous?.abort.abort()
    if (clearGhost) hide()
    if (reason === 'cancelled' && now() < cooldownUntil) status('cooldown', cooldownReason)
    else status('idle', reason)
  }
  function current(run) {
    const check = eligible(run.model)
    return !disposed && active === run && !run.abort.signal.aborted && !check.reason
      && scope(check.value) === run.scope && run.model.getVersionId?.() === run.version
      && samePosition(editor.getPosition?.(), run.position)
  }
  function wait(milliseconds, signal) {
    return new Promise((resolve, reject) => {
      let timer
      const done = () => { signal.removeEventListener('abort', stop); resolve() }
      const stop = () => { unschedule(timer); signal.removeEventListener('abort', stop); reject(aborted()) }
      if (signal.aborted) { reject(aborted()); return }
      signal.addEventListener('abort', stop, { once: true })
      timer = schedule(done, milliseconds)
    })
  }
  function withAbort(promise, signal) {
    return new Promise((resolve, reject) => {
      const stop = () => { signal.removeEventListener('abort', stop); reject(aborted()) }
      if (signal.aborted) { reject(aborted()); return }
      signal.addEventListener('abort', stop, { once: true })
      Promise.resolve(promise).then(value => { signal.removeEventListener('abort', stop); resolve(value) },
        error => { signal.removeEventListener('abort', stop); reject(error) })
    })
  }
  function content(model, position) {
    if (model.getOffsetAt && model.getPositionAt && model.getValueInRange && model.getValueLength) {
      const offset = model.getOffsetAt(position)
      const start = model.getPositionAt(Math.max(0, offset - INLINE_COMPLETION_LIMITS.prefix))
      const end = model.getPositionAt(Math.min(model.getValueLength(), offset + INLINE_COMPLETION_LIMITS.suffix))
      return {
        prefix: safeEdges(model.getValueInRange(new monaco.Range(start.lineNumber, start.column, position.lineNumber, position.column))),
        suffix: safeEdges(model.getValueInRange(new monaco.Range(position.lineNumber, position.column, end.lineNumber, end.column))),
      }
    }
    const text = model.getValue()
    const lines = text.split('\n')
    const offset = lines.slice(0, position.lineNumber - 1).reduce((length, line) => length + line.length + 1, 0) + position.column - 1
    return { prefix: safeEdges(text.slice(Math.max(0, offset - INLINE_COMPLETION_LIMITS.prefix), offset)), suffix: safeEdges(text.slice(offset, offset + INLINE_COMPLETION_LIMITS.suffix)) }
  }
  function cached(key) {
    const value = cache.get(key)
    if (!value) return null
    cache.delete(key)
    if (value.until <= now()) return null
    cache.set(key, value)
    return value
  }
  function remember(key, text) {
    cache.delete(key)
    cache.set(key, { text, until: now() + (text ? cacheTtlMs : Math.min(cacheTtlMs, 3000)) })
    while (cache.size > maxCacheEntries) cache.delete(cache.keys().next().value)
  }
  function completion(text, position) {
    return { items: text ? [{ insertText: text, range: new monaco.Range(position.lineNumber, position.column, position.lineNumber, position.column) }] : [] }
  }
  function subscribe(run, token) {
    const consumer = {}, stop = () => {
      run.consumers.delete(consumer)
      if (!run.consumers.size && active === run) cancel('cancelled')
    }
    run.consumers.add(consumer)
    const registration = token?.onCancellationRequested?.(stop)
    return run.promise.then(value => token?.isCancellationRequested ? null : value).finally(() => {
      registration?.dispose?.()
      run.consumers.delete(consumer)
    })
  }
  async function provide(model, position, completionContext, token) {
    if (disposed || token?.isCancellationRequested) return null
    const check = eligible(model)
    if (check.reason) { cancel(check.reason, true); status(check.reason === 'disabled' || check.reason === 'readonly' || check.reason === 'unavailable' ? 'disabled' : 'idle', check.reason); return null }
    if (!samePosition(editor.getPosition?.(), position)) return null
    const runScope = scope(check.value), version = model.getVersionId?.()
    const signature = JSON.stringify([runScope, String(model.uri || ''), version, position.lineNumber, position.column])
    if (active?.signature === signature) return subscribe(active, token)
    cancel()
    const run = { model, version, scope: runScope, signature, position: { ...position }, abort: new AbortController(), consumers: new Set() }
    active = run
    run.promise = (async () => {
      try {
        if (now() < cooldownUntil) { status('cooldown', cooldownReason); return null }
        const source = content(model, position)
        const key = JSON.stringify([runScope, check.value.language, position.lineNumber, position.column, source.prefix, source.suffix])
        const hit = cached(key)
        if (hit) { status(hit.text ? 'ready' : 'idle', hit.text ? undefined : 'empty', true); return completion(hit.text, position) }
        status('debouncing')
        const explicit = completionContext?.triggerKind === (monaco.languages.InlineCompletionTriggerKind?.Explicit ?? 1)
        if (!explicit && debounceMs > 0) await wait(debounceMs, run.abort.signal)
        if (!current(run)) return null
        status('loading')
        const payload = { project_id: check.value.projectId, session_id: check.value.sessionId || '', tree: check.value.tree || 'main',
          path: check.value.path, language: check.value.language || model.getLanguageId?.() || 'plaintext',
          ...source, line: position.lineNumber, column: position.column, document_version: version }
        const response = await withAbort(Promise.resolve().then(() => check.value.request(payload, { signal: run.abort.signal })), run.abort.signal)
        if (!current(run)) return null
        const reason = typeof response?.reason === 'string' ? response.reason : ''
        if (reason === 'cancelled') { status('idle', 'cancelled'); return null }
        if (reason && !['no_suggestion', 'empty_context'].includes(reason)) {
          cooldownUntil = now() + errorCooldownMs
          cooldownReason = FAILURE_REASONS.has(reason) ? reason : 'unavailable'
          status('cooldown', cooldownReason)
          return null
        }
        let text = typeof response === 'string' ? response : response?.text
        text = typeof text === 'string' && text.trim() ? safeEdges(text.slice(0, INLINE_COMPLETION_LIMITS.suggestion)) : ''
        remember(key, text)
        status(text ? 'ready' : 'idle', text ? undefined : 'empty', false)
        return completion(text, position)
      } catch (error) {
        if (!disposed && !run.abort.signal.aborted && current(run)) {
          cooldownUntil = now() + errorCooldownMs
          cooldownReason = [400, 404, 503].includes(error?.status) || error?.code === 'model_unavailable' ? 'unavailable' : 'error'
          status('cooldown', cooldownReason)
        }
        return null
      } finally { if (active === run) active = null }
    })()
    return subscribe(run, token)
  }
  function refresh() {
    if (disposed) return
    const value = context(), nextScope = scope(value)
    if (lastScope !== nextScope) { cancel('cancelled', true); cache.clear(); cooldownUntil = 0; lastScope = nextScope }
    const check = eligible()
    setEnabled(!check.reason)
    if (check.reason) { cancel(check.reason, true); status(['disabled', 'readonly', 'unavailable'].includes(check.reason) ? 'disabled' : 'idle', check.reason) }
    else if (!active) status(now() < cooldownUntil ? 'cooldown' : 'idle', now() < cooldownUntil ? cooldownReason : undefined)
  }
  function documentChanged() {
    if (!active || !current(active)) cancel('cancelled')
    refresh()
  }
  const register = (name, callback) => {
    const item = editor[name]?.(callback)
    if (item) disposables.push(item)
  }
  register('onDidChangeModelContent', documentChanged)
  register('onDidChangeModel', () => { cancel('cancelled', true); refresh() })
  register('onDidChangeCursorPosition', documentChanged)
  register('onDidChangeCursorSelection', () => { if (!emptySelection(editor.getSelection?.())) cancel('selection', true); else documentChanged() })
  register('onDidBlurEditorText', () => cancel('blur', true))
  register('onDidFocusEditorText', refresh)
  register('onDidCompositionStart', () => { composing = true; cancel('composition', true) })
  register('onDidCompositionEnd', () => { composing = false; refresh() })
  register('onKeyDown', event => { if (event.keyCode === monaco.KeyCode?.Escape) cancel('cancelled', true) })
  // Our cancellable 700ms debounce owns the wait; do not stack another native
  // debounce and minimum-show delay on top of that same provider request.
  const provider = { provideInlineCompletions: provide, disposeInlineCompletions() {}, debounceDelayMs: 0 }
  disposables.push(monaco.languages.registerInlineCompletionsProvider('*', provider))
  refresh()
  return {
    refresh, provide,
    trigger() {
      if (!disposed && !eligible().reason) {
        setEnabled(true)
        editor.trigger?.('code-agent.ai-completion', 'editor.action.inlineSuggest.trigger', {})
      }
    },
    dispose() {
      if (disposed) return
      disposed = true
      cancel('cancelled', true)
      for (const item of disposables.splice(0)) item?.dispose?.()
      cache.clear()
    },
  }
}
