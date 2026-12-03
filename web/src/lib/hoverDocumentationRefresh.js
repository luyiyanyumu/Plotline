// Monaco 0.56 has no HoverProvider.onDidChange. Keep this small adapter at the
// native-widget boundary; language/provider code must not depend on internals.
import { appendBusinessMeaning } from './businessMeaning.js'
import { compactSymbolHover } from './compactSymbolHover.js'
import { hoverMarkdownStrings } from './hoverDocumentation.js'
import { documentationTranslationProgress } from './symbolHoverDocumentation.js'

const CONTRIBUTION = 'editor.contrib.contentHover'
export const documentationInvalidatedMessage = '代码或依赖已变更，说明将在重新解析后更新。'
const invalidatedSections = [{ kind: 'plaintext', value: documentationInvalidatedMessage }]
const invalidatedHover = { sections: invalidatedSections, contents: hoverMarkdownStrings(invalidatedSections) }

function present(node) {
  if (!node?.isConnected || !node.getClientRects?.().length) return false
  const style = node.ownerDocument?.defaultView?.getComputedStyle?.(node)
  return style?.visibility !== 'hidden' && style?.display !== 'none'
}

function visible(editor, controller, wrapper) {
  return !!controller?.isHoverVisible && !!wrapper?.isVisible
    && present(editor.getDomNode?.()) && present(wrapper.getDomNode?.())
}

function sameContext(a, b) {
  return a && b && a.projectId === b.projectId && (a.tree || 'main') === (b.tree || 'main')
    && a.uri === b.uri && Number.isInteger(a.version) && a.version === b.version
    && (!a.serverId || !b.serverId || a.serverId === b.serverId)
}

function sameSymbol(model, range, position) {
  if (!position) return true // Some older servers only invalidate a document.
  if (!Number.isInteger(position.line) || position.line < 0 || !Number.isInteger(position.character) || position.character < 0) return false
  const line = position.line + 1, column = position.character + 1
  if (line !== range.startLineNumber) return false
  const word = model.getWordAtPosition?.({ lineNumber: range.startLineNumber, column: range.startColumn })
  return word ? column >= word.startColumn && column < word.endColumn
    : column >= range.startColumn && column <= range.endColumn
}

function matchesAnchor(model, range, change) {
  return change.progressive ? change.position?.line + 1 === range.startLineNumber && change.position?.character + 1 === range.startColumn
    : sameSymbol(model, range, change.position)
}

function replaceHoverPart(part, hover) {
  const source = Object.assign(Object.create(Object.getPrototypeOf(part.source)), part.source, { hover })
  return Object.assign(Object.create(Object.getPrototypeOf(part)), part, { source, contents: hover.contents })
}

function replaceHoverParts(wrapper, result, hoverParts) {
  // A filtered result delegates anchor filtering to its original result.
  // Start from the base result prototype so filtering keeps the new parts.
  const nextResult = Object.assign(Object.create(Object.getPrototypeOf(result.original || result)),
    { hoverParts, isComplete: result.isComplete, options: result.options })
  wrapper._setCurrentResult(nextResult)
}

/**
 * Refresh an already visible mouse hover at its original anchor, never at the
 * caret. contextForModel returns {projectId, tree, uri, version}, where version
 * is the LSP document revision (not necessarily Monaco's model revision).
 *
 * The two private members below are verified against installed Monaco 0.56:
 * ContentHoverController._onHoverContentsChanged / _contentWidget and
 * ContentHoverWidgetWrapper._currentResult / _startShowingOrUpdateHover.
 * Progressive updates also use MarkdownHover.source and _setCurrentResult
 * to replace just the documentation without hiding the current widget.
 * Feature-detect all of them and fail closed on other Monaco versions.
 */
export function createHoverDocumentationRefresh({ editor, contextForModel, readCachedHover } = {}) {
  const subscriptions = [], stale = new WeakSet()
  let disposed = false, snapshot = null, deferred = null, activeRead = null, controller
  try { controller = editor?.getContribution?.(CONTRIBUTION) } catch { /* An unmounted editor is inert. */ }
  const event = controller?._onHoverContentsChanged?.event
  const supported = !!editor && typeof contextForModel === 'function' && typeof event === 'function'
  const invalidate = () => {
    const result = controller?._contentWidget?._currentResult
    if (result && typeof result === 'object') stale.add(result)
    snapshot = null
    deferred = null
    activeRead = null
  }
  const capture = () => {
    const wrapper = controller?._contentWidget, result = wrapper?._currentResult, model = editor?.getModel?.()
    if (disposed || !visible(editor, controller, wrapper) || !result || stale.has(result) || !model || model.isDisposed?.()) return
    const anchor = result.options?.anchor, context = contextForModel(model)
    if (anchor?.type !== 1 || !anchor.range || !context?.uri || !Number.isInteger(context.version)) return
    snapshot = { wrapper, result, anchor, model, modelVersion: model.getVersionId?.(), context: { ...context } }
    if (deferred && deferred.model === model && deferred.modelVersion === snapshot.modelVersion
      && deferred.options === result.options && deferred.expires > Date.now()) {
      const update = deferred.change
      if (update.progressive && result.isComplete === false) return
      deferred = null
      // A fast translation can finish before Monaco renders its pending
      // receipt. Consume that one terminal notification only when this same
      // in-flight operation actually becomes a visible pending card.
      const pending = result.hoverParts?.some(part => part.contents?.some(content =>
        /正在翻译中文说明|中文说明准备中|尚未翻译/.test(content?.value || '')))
      if (pending || update.progressive) queueMicrotask(() => {
        if (snapshot?.result === result) refreshCurrent(update)
      })
    }
  }
  const canRefresh = (target, change) => {
    const { wrapper, result, anchor, model, modelVersion, context } = target
    return !disposed && !model.isDisposed?.() && model === editor.getModel?.() && model.getVersionId?.() === modelVersion
      && wrapper === controller._contentWidget && wrapper._currentResult === result && !stale.has(result)
      && visible(editor, controller, wrapper) && (change.status === 'invalidated' || !wrapper.isFocused && !result.options?.shouldFocus)
      && sameContext(context, contextForModel(model)) && sameContext(context, change)
      && matchesAnchor(model, anchor.range, change)
  }

  const refreshProgressive = (target, change) => {
    const { wrapper, result, context } = target
    if (!change.position || result.isComplete === false || !Array.isArray(result.hoverParts)
      || typeof readCachedHover !== 'function' || typeof wrapper._setCurrentResult !== 'function') return false
    const position = { lineNumber: change.position.line + 1, column: change.position.character + 1 }
    const part = result.hoverParts.find(item => item.source?.hoverPosition?.lineNumber === position.lineNumber
      && item.source.hoverPosition.column === position.column && item.source.hover?.documentation_translation?.progressive === true)
    const oldHover = part?.source.hover, previous = oldHover?.documentation_translation
    const oldProgress = documentationTranslationProgress(previous)
    if (!oldProgress || previous.status !== 'pending' || change.status === 'pending' && oldProgress.translated > 0) return false
    if (activeRead?.result === result) { activeRead.next = change; return true }
    const request = { result, next: null }
    activeRead = request
    const token = { get isCancellationRequested() { return !canRefresh(target, change) } }
    void Promise.resolve().then(() => readCachedHover(context, position, token)).then(hover => {
      const metadata = hover?.documentation_translation, progress = documentationTranslationProgress(metadata)
      if (!canRefresh(target, change) || !progress || progress.total !== oldProgress.total || progress.translated < oldProgress.translated
        || metadata.status === 'pending' && progress.translated === oldProgress.translated) return
      const updated = compactSymbolHover(appendBusinessMeaning(hover, oldHover.business))
      if (!updated?.contents?.length) return
      replaceHoverParts(wrapper, result, result.hoverParts.map(item => item === part ? replaceHoverPart(part, updated) : item))
    }).catch(() => { /* A cache miss or disconnection leaves the old card visible. */ }).finally(() => {
      if (activeRead !== request) return
      activeRead = null
      if (request.next) refreshCurrent(request.next)
    })
    return true
  }

  const refreshCurrent = change => {
    if (!snapshot || !canRefresh(snapshot, change)) return false
    if (change.progressive) return refreshProgressive(snapshot, change)
    const { wrapper, result, anchor } = snapshot
    if (change.status === 'invalidated') {
      invalidate()
      if (Array.isArray(result.hoverParts) && typeof wrapper._setCurrentResult === 'function') {
        const parts = result.hoverParts.map(part => {
          const hover = part.source?.hover
          return Array.isArray(hover?.sections) && !hover.localOnly ? replaceHoverPart(part, invalidatedHover) : part
        })
        if (parts.some((part, index) => part !== result.hoverParts[index])) {
          wrapper._hoverOperation?.cancel?.()
          replaceHoverParts(wrapper, result, parts)
          return true
        }
        if (result.isComplete) return false // Diagnostics and local syntax do not depend on the server revision.
      }
      if (typeof wrapper.hide !== 'function') return false
      wrapper.hide()
      return true
    }
    if (result.hoverParts?.some(part => part.source?.hover?.documentation_translation?.progressive === true)) return false
    if (typeof wrapper.hide !== 'function' || typeof wrapper._startShowingOrUpdateHover !== 'function') return false
    // hide() cancels computation and clears both operation.options and the
    // old result: starting again at an identical anchor otherwise short-circuits.
    const source = result.options.source ?? 0
    snapshot = null
    wrapper.hide()
    wrapper._startShowingOrUpdateHover(anchor, 1 /* Immediate */, source, false, null)
    return true
  }
  if (supported) {
    subscriptions.push(event(capture))
    for (const method of ['onDidChangeModel', 'onDidChangeModelContent', 'onDidDispose']) {
      if (typeof editor[method] === 'function') subscriptions.push(editor[method](invalidate))
    }
    capture()
  }
  return {
    supported,
    refresh(change) {
      if (disposed || !supported || !change
        || (change.status != null && change.status !== 'ready' && change.status !== 'failed' && change.status !== 'invalidated'
          && !(change.status === 'pending' && documentationTranslationProgress(change)?.translated > 0))) return false
      if (refreshCurrent(change)) return true
      // Do not resurrect hidden hovers. Only remember a notification for an
      // already running native computation; hide/cancel clears its options.
      const model = editor.getModel?.(), wrapper = controller._contentWidget
      const options = wrapper?._hoverOperation?.options, anchor = options?.anchor
      if (!wrapper?._currentResult) snapshot = null
      const awaitingProgressive = change.progressive && wrapper?._currentResult?.isComplete === false
      if ((!snapshot && !wrapper?._currentResult || awaitingProgressive) && model && !model.isDisposed?.() && present(editor.getDomNode?.())
        && anchor?.type === 1 && anchor.range && (change.status === 'invalidated' || !options.shouldFocus && !wrapper.isFocused)
        && sameContext(contextForModel(model), change) && matchesAnchor(model, anchor.range, change)) {
        if (change.status === 'invalidated') {
          if (typeof wrapper.hide !== 'function') return false
          invalidate()
          wrapper.hide()
          return true
        }
        deferred = { change: { ...change }, model, modelVersion: model.getVersionId?.(), options, expires: Date.now() + 5000 }
      }
      return false
    },
    dispose() {
      if (disposed) return
      disposed = true
      snapshot = null
      deferred = null
      activeRead = null
      for (const subscription of subscriptions) subscription?.dispose?.()
      subscriptions.length = 0
    },
  }
}
