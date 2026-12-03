// Public cache invalidation only. Never include connection values or credentials.
export const MODEL_CHANGE_EVENT = 'code-agent-models-changed'
export const MODEL_REVISION_KEY = 'code-agent:model-context-revision'

export function isModelMutation(method, path) {
  if (!['PUT', 'POST', 'PATCH', 'DELETE'].includes(String(method).toUpperCase())) return false
  const route = String(path).split('?')[0]
  if (route === '/api/v1/settings/model') return true
  if (/^\/api\/v1\/sessions\/[^/]+\/model$/.test(route)) return true
  return !route.endsWith('/probe') && /^\/api\/v1\/model-profiles(?:\/[^/]+)?(?:\/(?:activate|models(?:\/reset)?))?$/.test(route)
}

export function readModelRevision() {
  try { return String(globalThis.localStorage?.getItem(MODEL_REVISION_KEY) || '0').slice(0, 100) }
  catch { return '0' }
}

export function notifyModelMutation(method, path) {
  if (!isModelMutation(method, path)) return
  const revision = `${Date.now()}:${Math.random().toString(36).slice(2)}`
  try { globalThis.localStorage?.setItem(MODEL_REVISION_KEY, revision) } catch { /* Same-window event still invalidates. */ }
  try { globalThis.window?.dispatchEvent?.(new CustomEvent(MODEL_CHANGE_EVENT, { detail: { revision } })) }
  catch { /* Optional UI notification must not change a successful configuration write. */ }
}
