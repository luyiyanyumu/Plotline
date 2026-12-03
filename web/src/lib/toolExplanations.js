// Only public operation explanations belong in tool cards. The server can
// supplement missing fields; provider thinking streams are never a fallback.
const text = (value, limit) => typeof value === 'string' ? value.trim().slice(0, limit) : ''
export function normalizeToolExplanation(value) {
  const record = value && typeof value === 'object' && !Array.isArray(value) ? value : {}
  const purpose = text(record.purpose, 4000), basis = text(record.basis, 800)
  const effects = (Array.isArray(record.effects) ? record.effects : [record.effects])
    .map(effect => text(effect, 2000)).filter(Boolean).slice(0, 12)
  const provided = !!(purpose || basis || effects.length)
  const source = provided ? (['agent', 'system', 'mixed'].includes(record.source) ? record.source : 'agent') : 'missing'
  return { purpose, basis, effects, source }
}
export function toolArguments(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return value
  return Object.fromEntries(Object.entries(value).filter(([key]) => key !== '_approval'))
}
export function explanationForTool(payload) {
  // New records carry their explanation separately from executable arguments.
  // Existing records retain the same explicit declaration in reserved metadata.
  if (payload?.explanation != null) return normalizeToolExplanation(payload.explanation)
  const explanation = normalizeToolExplanation(payload?.call?.arguments?._approval)
  // Legacy reserved arguments were authored by the model, not by the server.
  // A model-supplied source label cannot turn them into system-generated data.
  return { ...explanation, source: explanation.source === 'missing' ? 'missing' : 'agent' }
}
