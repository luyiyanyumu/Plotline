// One language-service lifetime per project/worktree, independent of the editor tab.
// Client injection keeps document/version lifecycle testable without Monaco or a socket.
const slotKey = (lang, serverId = '') => `${lang}\0${serverId}`

export class WorkspaceLanguageService {
  constructor({ clientClass, projectId, tree = 'main', sessionId = '', onStatus = () => {},
    onCapabilities = () => {}, onWorkspaceEdit = () => {}, onDiagnostics = () => {}, onNavigate = () => false,
    canEdit = () => false, delay = 250, setTimer = (fn, milliseconds) => setTimeout(fn, milliseconds), clearTimer = id => clearTimeout(id) } = {}) {
    this.clientClass = clientClass
    this.projectId = projectId
    this.tree = tree || 'main'
    this.sessionId = sessionId
    this.onStatus = onStatus
    this.onCapabilities = onCapabilities
    this.onWorkspaceEdit = onWorkspaceEdit
    this.onDiagnostics = onDiagnostics
    this.onNavigate = onNavigate
    this.canEdit = canEdit
    this.delay = delay
    this.setTimer = setTimer
    this.clearTimer = clearTimer
    this.documents = new Map()
    this.keys = new Map()
    this.clients = new Map()
    this.recentLanguages = []
    this.capacityLimited = false
    this.disposed = false
  }

  _ensureClient(lang, serverId = '') {
    const key = slotKey(lang, serverId)
    if (this.clients.has(key)) return this.clients.get(key)
    const slot = { lang, serverId, state: 'connecting', detail: '', client: null, ready: null }
    const current = () => !this.disposed && this.clients.get(key) === slot
    const context = { projectId: this.projectId, tree: this.tree, lang, serverId }
    const client = new this.clientClass({
      ...context, sessionId: this.sessionId, canEdit: model => current() && this.canEdit(model),
      onStatus: (state, detail = '') => {
        if (!current()) return
        slot.state = state; slot.detail = detail
        this.onStatus({ ...context, state, detail, client })
        if (state === 'ready') Promise.resolve().then(() => this._flushSlot(slot))
      },
      onCapabilities: capabilities => { if (current()) this.onCapabilities({ ...context, capabilities, client }) },
      onDiagnostics: (uri, diagnostics, version) => { if (current()) this.onDiagnostics({ ...context, uri, diagnostics, version }) },
      onWorkspaceEdit: payload => current() ? this.onWorkspaceEdit({ ...payload, ...context }) : false,
      onNavigate: payload => current() ? this.onNavigate({ ...payload, ...context }) : false,
    })
    slot.client = client
    this.clients.set(key, slot)
    this._connectSlot(slot)
    return slot
  }

  _connectSlot(slot) {
    const key = slotKey(slot.lang, slot.serverId), client = slot.client
    const current = () => !this.disposed && this.clients.get(key) === slot
    const context = { projectId: this.projectId, tree: this.tree, lang: slot.lang, serverId: slot.serverId }
    slot.state = 'connecting'; slot.detail = ''
    try {
      client.connect()
      const ready = Promise.resolve(client.waitForReady()).then(() => {
        if (!current() || slot.ready !== ready) return null
        slot.state = 'ready'
        this._flushSlot(slot)
        this.onStatus({ ...context, state: 'ready', detail: slot.detail, client })
        this.onCapabilities({ ...context, capabilities: client.capabilities || {}, client })
        return client
      }).catch(error => {
        if (current() && slot.ready === ready && slot.state === 'connecting') {
          slot.state = 'error'; slot.detail = error.message
          this.onStatus({ ...context, state: 'error', detail: error.message, client })
        }
        return null
      })
      slot.ready = ready
    } catch (error) {
      slot.state = 'error'; slot.detail = error.message
      slot.ready = Promise.resolve(null)
      this.onStatus({ ...context, state: 'error', detail: error.message, client })
    }
    return slot.ready
  }

  _flushSlot(slot, uri, openOnly = false) {
    if (this.disposed || slot.state !== 'ready' || slot.client.disposed) return
    const key = slotKey(slot.lang, slot.serverId)
    for (const record of this.documents.values()) {
      if ((uri && uri !== record.uri) || record.lang !== slot.lang || !record.servers.has(slot.serverId)) continue
      const opened = slot.client.documents.has(record.uri)
      if (!opened) {
        slot.client.openDocument({ uri: record.uri, text: record.text, model: record.model })
        record.sent.set(key, record.text)
      } else {
        const entry = slot.client.documents.get(record.uri)
        if (entry && record.model && entry.model !== record.model) entry.model = record.model
        if (!openOnly && record.sent.get(key) !== record.text) {
          slot.client.changeDocument(record.uri, record.text)
          record.sent.set(key, record.text)
        }
      }
      if (!openOnly && record.saveSeq && record.savedSent.get(key) !== record.saveSeq) {
        slot.client.saveDocument(record.uri, record.savedText)
        record.savedSent.set(key, record.saveSeq)
      }
    }
    if (slot.client.documents.size) slot.client.registerProviders()
  }

  _connectionPlan(rows, activeKey, maxSessions) {
    const plan = new Map()
    const include = (lang, serverId) => {
      if (!this.capacityLimited || plan.size < maxSessions) plan.set(slotKey(lang, serverId), { lang, serverId })
    }
    if (!this.capacityLimited) {
      for (const { lang, servers } of rows) for (const id of servers || ['']) include(lang, id)
      return plan
    }

    // The active alias is last in the editor's rows and owns the final model
    // and server list for its URI.
    const byUri = new Map(rows.map(row => [row.uri, row]))
    const byLanguage = new Map()
    for (const { lang, servers } of byUri.values()) {
      if (!byLanguage.has(lang)) byLanguage.set(lang, new Set())
      for (const id of servers || ['']) byLanguage.get(lang).add(id)
    }
    const active = byUri.get(rows.find(row => row.key === activeKey)?.uri)
    this.recentLanguages = [...new Set([active?.lang, ...this.recentLanguages])]
      .filter(lang => byLanguage.has(lang))
    const languages = new Set([...this.recentLanguages, ...byLanguage.keys()])
    if (active) for (const id of active.servers || ['']) include(active.lang, id)
    for (const lang of languages) {
      const primary = byLanguage.get(lang).values().next()
      if (!primary.done) include(lang, primary.value)
    }
    for (const lang of languages) for (const id of byLanguage.get(lang)) include(lang, id)
    return plan
  }

  _releaseUnusedClients() {
    const desired = new Set(), languages = new Set()
    for (const record of this.documents.values()) {
      languages.add(record.lang)
      for (const id of record.servers) desired.add(slotKey(record.lang, id))
    }
    for (const [key, slot] of this.clients) {
      if (!desired.has(key) && (this.capacityLimited || languages.has(slot.lang))) {
        this.clients.delete(key)
        slot.client.dispose()
      }
    }
    return desired
  }

  // Keep inactive drafts and models even if the server budget pauses analysis.
  syncDocuments(rows = [], { activeKey, maxSessions } = {}) {
    if (this.disposed) return Promise.resolve([])
    const validRows = rows.filter(row => row?.key && row.uri && row.lang && typeof row.text === 'string')
    this.capacityLimited = Number.isInteger(maxSessions) && maxSessions > 0
    const plan = this._connectionPlan(validRows, activeKey, maxSessions)
    const seen = new Set(), pending = new Set()
    for (const row of validRows) {
      seen.add(row.key)
      const previous = this.keys.get(row.key)
      if (previous && previous !== row.uri) this._closeDocument(row.key)
      let record = this.documents.get(row.uri)
      if (record && record.lang !== row.lang) {
        for (const key of [...record.keys]) this._closeDocument(key)
        record = null
      }
      if (!record) {
        record = { uri: row.uri, lang: row.lang, text: row.text, model: row.model,
          keys: new Set(), servers: new Set(), sent: new Map(), timer: null,
          saveSeq: 0, savedText: null, savedSent: new Map() }
        this.documents.set(row.uri, record)
      }
      record.keys.add(row.key); this.keys.set(row.key, row.uri)
      if (row.model) record.model = row.model
      const desiredServers = new Set([...(row.servers || [''])].filter(id => plan.has(slotKey(row.lang, id))))
      for (const serverId of record.servers) if (!desiredServers.has(serverId)) {
        const key = slotKey(record.lang, serverId), slot = this.clients.get(key)
        if (slot?.client.documents.has(record.uri)) slot.client.closeDocument(record.uri)
        record.sent.delete(key); record.savedSent.delete(key)
      }
      record.servers = desiredServers
      this.changeDocument(row.uri, row.text)
    }
    for (const key of [...this.keys.keys()]) if (!seen.has(key)) this._closeDocument(key)
    // Give retired connections a chance to release their backend slot before
    // the active file and the other selected services connect.
    const desired = this._releaseUnusedClients()
    for (const [key, { lang, serverId }] of plan) {
      if (desired.has(key)) pending.add(this._ensureClient(lang, serverId).ready)
    }
    for (const slot of this.clients.values()) this._flushSlot(slot, undefined, true)
    return Promise.allSettled([...pending])
  }

  changeDocument(uri, text) {
    const record = this.documents.get(uri)
    if (this.disposed || !record || typeof text !== 'string' || record.text === text) return
    record.text = text
    if (record.timer != null) this.clearTimer(record.timer)
    record.timer = this.setTimer(() => { record.timer = null; this.flushDocument(uri) }, this.delay)
  }

  flushDocument(uri) {
    const record = this.documents.get(uri)
    if (this.disposed || !record) return false
    if (record.timer != null) { this.clearTimer(record.timer); record.timer = null }
    for (const slot of this.clients.values()) this._flushSlot(slot, uri)
    return true
  }

  notifySaved({ key, uri, text }) {
    uri = uri || this.keys.get(key)
    const record = this.documents.get(uri)
    if (this.disposed || !record || typeof text !== 'string') return false
    // didSave describes the submitted disk revision, while didChange continues
    // to describe any newer draft typed during the save request.
    record.savedText = text; record.saveSeq += 1
    this.flushDocument(uri)
    return true
  }

  closeDocument(document) {
    const closed = this._closeDocument(document)
    if (closed && this.capacityLimited) this._releaseUnusedClients()
    return closed
  }

  _closeDocument(document) {
    const key = typeof document === 'string' ? document : document?.key
    const uri = this.keys.get(key) || document?.uri || document?.file?.uri
    const record = uri && this.documents.get(uri)
    if (!record) return false
    if (key && !record.keys.has(key)) return false
    if (key) { record.keys.delete(key); this.keys.delete(key) }
    else { for (const item of record.keys) this.keys.delete(item); record.keys.clear() }
    if (record.keys.size) return true
    if (record.timer != null) this.clearTimer(record.timer)
    for (const slot of this.clients.values()) if (slot.client.documents.has(uri)) slot.client.closeDocument(uri)
    this.documents.delete(uri)
    return true
  }

  clientsFor(lang) { return [...this.clients.values()].filter(slot => slot.lang === lang && slot.state === 'ready').map(slot => slot.client) }
  statesFor(lang) { return [...this.clients.values()].filter(slot => slot.lang === lang) }
  clientFor(lang, capability) {
    const clients = this.clientsFor(lang).filter(client => !capability || client.capabilities?.[capability])
    if (capability === 'hoverProvider') return clients.reduce((best, client) => !best
      || (client.hoverPriority || 0) > (best.hoverPriority || 0) ? client : best, null)
    return clients[0] || null
  }

  reconnect() {
    if (this.disposed) return Promise.resolve([])
    return Promise.allSettled([...this.clients.values()].filter(slot => ['error', 'closed'].includes(slot.state))
      .map(slot => this._connectSlot(slot)))
  }

  dispose() {
    if (this.disposed) return
    this.disposed = true
    for (const record of this.documents.values()) if (record.timer != null) this.clearTimer(record.timer)
    for (const slot of this.clients.values()) {
      for (const uri of [...slot.client.documents.keys()]) slot.client.closeDocument(uri)
      slot.client.dispose()
    }
    this.documents.clear(); this.keys.clear(); this.clients.clear()
  }
}
