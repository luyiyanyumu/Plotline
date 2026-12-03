// Address drafts belong to an HTML entry. Discovery is transient: an address
// found in a configuration file is not evidence that its service is running.
export function localDesignAddress(value, { route = false } = {}) {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
      && !url.username && !url.password && !['8765', '5175'].includes(url.port)
      && (route || (!url.search && !url.hash)) ? url.href : ''
  } catch { return '' }
}

export function normalizeDesignDiscovery(discovery, runtime, apiSuggestion) {
  const normalize = (item, fallback, source) => {
    const explicit = localDesignAddress(item?.url)
    const url = explicit || localDesignAddress(fallback)
    return { url, source: url ? String(explicit ? item?.source || source : source).slice(0, 240) : '', ready: Boolean(explicit && item?.ready === true) }
  }
  return {
    frontend: normalize(discovery?.frontend, runtime?.requires_dev_server ? runtime?.suggested_url : '', '项目启动配置'),
    api: normalize(discovery?.api, apiSuggestion, '项目接口配置'),
  }
}

const emptyAddress = () => ({ url: '', apiUrl: '', urlEdited: false, apiEdited: false })
const entryRecord = (state, path) => Object.hasOwn(state.entryAddresses, path) ? state.entryAddresses[path] : null

export function restoreDesignAddresses(stored) {
  const entries = Object.create(null)
  for (const [path, value] of Object.entries(stored?.entryAddresses || {}).slice(0, 200)) {
    if (!path || !value || typeof value !== 'object') continue
    entries[path] = { url: localDesignAddress(value.url, { route: true }), apiUrl: localDesignAddress(value.apiUrl), urlEdited: value.urlEdited === true, apiEdited: value.apiEdited === true }
  }
  if (stored?.entryPath && !Object.hasOwn(entries, stored.entryPath)) {
    entries[stored.entryPath] = { url: localDesignAddress(stored.url, { route: true }), apiUrl: localDesignAddress(stored.apiUrl), urlEdited: !!stored.url, apiEdited: !!stored.apiUrl }
  }
  return entries
}

export function rememberDesignAddress(state) {
  if (!state.addressEntry) return
  let record = entryRecord(state, state.addressEntry)
  if (!record) record = state.entryAddresses[state.addressEntry] = emptyAddress()
  // Direct state updates, including legacy integrations, count as manual edits.
  if (state.url !== record.url) record.urlEdited = true
  if (state.apiUrl !== record.apiUrl) record.apiEdited = true
  record.url = String(state.url || '').slice(0, 4096)
  record.apiUrl = String(state.apiUrl || '').slice(0, 4096)
}

export function selectDesignAddress(state) {
  if (state.addressEntry === state.entryPath && entryRecord(state, state.entryPath)) {
    rememberDesignAddress(state)
    return entryRecord(state, state.entryPath)
  }
  const first = !state.addressEntry
  rememberDesignAddress(state)
  let record = entryRecord(state, state.entryPath)
  if (!record) record = state.entryAddresses[state.entryPath] = first
    ? { ...emptyAddress(), url: state.url || '', apiUrl: state.apiUrl || '', urlEdited: !!state.url, apiEdited: !!state.apiUrl }
    : emptyAddress()
  state.addressEntry = state.entryPath
  state.url = record.url
  state.apiUrl = record.apiUrl
  return record
}

export function editDesignAddress(state, field, value) {
  if (!['url', 'apiUrl'].includes(field)) return
  const record = selectDesignAddress(state)
  state[field] = record[field] = String(value || '').slice(0, 4096)
  record[field === 'url' ? 'urlEdited' : 'apiEdited'] = true
}

export function applyDesignDiscovery(state, discovery) {
  const record = selectDesignAddress(state)
  record.discovery = discovery
  for (const [field, flag, suggestion] of [['url', 'urlEdited', discovery.frontend], ['apiUrl', 'apiEdited', discovery.api]]) {
    if (!record[flag]) state[field] = record[field] = suggestion.url
  }
  return record
}

export function claimDesignAutoConnection(record) {
  const candidate = record.discovery?.frontend
  if (record.urlEdited || !candidate?.ready || !candidate.url || record.url !== candidate.url) return false
  record.attemptedUrls ||= []
  if (record.attemptedUrls.includes(candidate.url)) return false
  record.attemptedUrls.push(candidate.url)
  return true
}

export function serializeDesignAddresses(state) {
  rememberDesignAddress(state)
  return Object.fromEntries(Object.entries(state.entryAddresses).slice(-200).map(([path, value]) => [path, {
    url: localDesignAddress(value.url, { route: true }), apiUrl: localDesignAddress(value.apiUrl),
    urlEdited: value.urlEdited === true, apiEdited: value.apiEdited === true,
  }]))
}
