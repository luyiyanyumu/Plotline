// Monaco 0.56's built-in workers remain available offline. Route their hover
// receipts through the same application projection as external LSP documents;
// only their independently registered hover providers are disabled.
import { getTokenHover, registerTokenHoverSource } from './tokenHover.js'

const installations = new WeakMap()
const sources = new Set()
const supported = new Set(['typescript', 'javascript', 'css', 'scss', 'less', 'html', 'handlebars', 'razor', 'json'])

async function createWorkerProvider(descriptor) {
  if (descriptor.kind === 'typescript') {
    const { QuickInfoAdapter } = await import('monaco-editor/languages/features/typescript/languageFeatures')
    return new QuickInfoAdapter(await descriptor.getWorker())
  }
  const { HoverAdapter } = await import('monaco-editor/languages/features/common/lspLanguageFeatures')
  if (descriptor.getWorker) return new HoverAdapter(await descriptor.getWorker())
  // CSS/HTML expose no public getWorker in 0.56. Use the exact exported worker
  // manager that their native adapter uses. It lazily starts one worker per
  // language, follows data/settings changes, and stops after two idle minutes.
  const { WorkerManager } = descriptor.kind === 'css'
    ? await import('monaco-editor/languages/features/css/workerManager')
    : await import('monaco-editor/languages/features/html/workerManager')
  const manager = new WorkerManager(descriptor.defaults)
  const adapter = new HoverAdapter((...resources) => manager.getLanguageServiceWorker(...resources))
  return { provideHover: (...args) => adapter.provideHover(...args), dispose: () => manager.dispose() }
}

export function builtinHoverReceipt(result) {
  if (!result || !Array.isArray(result.contents)) return null
  const contents = result.contents.flatMap(section => {
    if (typeof section === 'string') return [section]
    if (!section || typeof section.value !== 'string' || !section.value.trim()) return []
    // Never copy Monaco MarkdownString trust/HTML/baseUri flags into LSP data.
    return [typeof section.language === 'string'
      ? { language: section.language, value: section.value } : { kind: 'markdown', value: section.value }]
  })
  if (!contents.length) return null
  const range = result.range
  const validRange = range && ['startLineNumber', 'startColumn', 'endLineNumber', 'endColumn']
    .every(key => Number.isInteger(range[key]) && range[key] >= 1)
    && (range.endLineNumber > range.startLineNumber || range.endLineNumber === range.startLineNumber && range.endColumn >= range.startColumn)
  return { contents, ...(validRange ? { range: { start: { line: range.startLineNumber - 1, character: range.startColumn - 1 },
    end: { line: range.endLineNumber - 1, character: range.endColumn - 1 } } } : {}) }
}

function bounded(task, token, timeoutMs) {
  let timer, cancellation
  const abandoned = new Promise(resolve => {
    timer = setTimeout(() => resolve(null), timeoutMs)
    cancellation = token?.onCancellationRequested?.(() => resolve(null))
    if (token?.isCancellationRequested) resolve(null)
  })
  return Promise.race([task, abandoned]).finally(() => { clearTimeout(timer); cancellation?.dispose?.() })
}

export function installBuiltinHoverSources(monaco, descriptors, {
  createProvider = createWorkerProvider, register = registerTokenHoverSource, enhance = getTokenHover, timeoutMs = 5000,
} = {}) {
  if (installations.has(monaco)) return installations.get(monaco)
  const entries = new Map(), previousModes = []
  let disposed = false
  for (const descriptor of descriptors || []) {
    if (!supported.has(descriptor.language) || !descriptor.defaults?.setModeConfiguration) continue
    const defaults = descriptor.defaults, original = defaults.modeConfiguration || {}
    // Mode changes also affect completions, diagnostics and formatting. Preserve
    // every current flag; disable the native hover registration alone.
    defaults.setModeConfiguration({ ...original, hovers: false })
    previousModes.push({ defaults, hovers: original.hovers })
    entries.set(descriptor.language, { descriptor, provider: null, pending: null })
  }
  const owns = model => !disposed && !!model && !model.isDisposed?.() && entries.has(model.getLanguageId?.())
    && (!monaco.editor?.getModel || monaco.editor.getModel(model.uri) === model)
  const source = {
    priority: -1,
    fallback: true,
    matches: owns,
    async provide(model, position, token) {
      if (!owns(model) || token?.isCancellationRequested) return null
      const language = model.getLanguageId(), version = model.getVersionId?.(), entry = entries.get(language)
      const current = () => owns(model) && model.getLanguageId() === language && model.getVersionId?.() === version && !token?.isCancellationRequested
      try {
        if (!entry.provider && !entry.pending) {
          entry.pending = Promise.resolve().then(() => createProvider(entry.descriptor)).then(provider => {
            entry.pending = null
            if (disposed) { provider?.dispose?.(); return null }
            entry.provider = provider
            return provider
          }, error => { entry.pending = null; throw error })
        }
        const provider = entry.provider || await bounded(entry.pending, token, timeoutMs)
        if (!provider || !current()) return null
        const raw = await bounded(Promise.resolve().then(() => provider.provideHover(model, position, token)), token, timeoutMs)
        if (!current()) return null
        const receipt = builtinHoverReceipt(raw)
        const document = receipt && enhance(model, position, receipt)
        return document ? { ...document, source: '内置语言服务',
          // These receipts are local worker data, not an external LSP cache
          // entry. Keep the original readable; its LSP-only retry action could
          // never translate an offline document and must not be offered.
          ...(document.untranslated ? { documentation_translation: { status: 'untranslated', retryable: false } } : {}),
        } : null
      } catch {
        // Worker failures do not affect other editor features or cancel an LSP
        // result. Current local syntax/semantic explanations remain available.
        return current() ? enhance(model, position) : null
      }
    },
  }
  const registration = register(source)
  sources.add(source)
  const installation = { source, dispose() {
    if (disposed) return
    disposed = true
    registration?.dispose?.(); sources.delete(source); installations.delete(monaco)
    for (const entry of entries.values()) entry.provider?.dispose?.()
    for (const { defaults, hovers } of previousModes) {
      if (defaults.modeConfiguration?.hovers === false) defaults.setModeConfiguration({ ...defaults.modeConfiguration, hovers })
    }
  } }
  installations.set(monaco, installation)
  return installation
}

// The full-documentation command can use the same offline source when no
// external language server is connected. Never query all workers or models.
export async function getBuiltinHover(model, position, token) {
  const source = [...sources].find(candidate => candidate.matches(model))
  return source ? source.provide(model, position, token) : null
}
