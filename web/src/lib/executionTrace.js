/** Public Code-agent events -> trace records. Never reads private protocol state. */
import { deriveTrajectoryTimeline } from '../vendor/deepseek-trajectory/timeline.js'
import { incompleteCompletion, internalMessagePresentation } from './sessionPresentation.js'

const PRIVATE_KEYS = new Set(['_approval', '_provider_payload', 'provider_payload', 'reasoning_content', 'thinking', 'reasoning', 'thinking_delta'])
const plain = value => typeof value === 'string' ? value : ''
const timestamp = value => typeof value === 'number' && Number.isFinite(value) && value > 0 ? value * 1000 : null
const failed = value => /^(?:\[tool error\]|\[permission denied\]|\[error\])/.test(value)
  || /^exit_code=(-?[1-9]\d*)\b/.test(value)
const statusNames = { running: '执行中', pending: '等待派发', waiting: '等待批准', ok: '完成', failed: '失败', cancelled: '已停止', unknown: '缺少结束记录', incomplete: '尚未完成' }
export const traceStatusLabel = state => statusNames[state] || ''

/** Drop metadata/private fields recursively without changing the original event. */
export function traceArguments(value, depth = 0) {
  if (depth > 18) return '[嵌套内容过深]'
  if (Array.isArray(value)) return value.map(item => traceArguments(item, depth + 1))
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value)
    .filter(([key]) => !PRIVATE_KEYS.has(key)).map(([key, item]) => [key, traceArguments(item, depth + 1)]))
  return value
}

function explanation(value) {
  if (!value || typeof value !== 'object') return null
  const text = entry => Array.isArray(entry) ? entry.filter(item => typeof item === 'string') : plain(entry)
  const result = { purpose: plain(value.purpose), basis: plain(value.basis), effects: text(value.effects),
    source: ['system', 'mixed'].includes(value.source) ? value.source : 'agent' }
  return result.purpose || result.basis || result.effects?.length ? result : null
}

function argumentsOf(value) {
  if (typeof value !== 'string') return value && typeof value === 'object' ? value : {}
  try { return JSON.parse(value) } catch { return { raw: value } }
}

/** Stable seq deduplication permits overlapping history/live pages. */
export function projectExecutionTrace(events, { busy = false } = {}) {
  const unique = new Map()
  for (const event of Array.isArray(events) ? events : []) {
    if (Number.isInteger(event?.seq) && event.seq > 0) unique.set(event.seq, event)
  }
  const sorted = [...unique.values()].sort((left, right) => left.seq - right.seq)
  const rows = [], calls = new Map(), requests = new Map(), ended = new Map()
  let turn = 0, lastModel = null, order = 0
  function row(event, kind, text = '') {
    const record = { id: `trace-${event.seq}-${kind}`, seq: event.seq, kind, turn, text,
      startedAt: timestamp(event.ts), elapsedMs: null, state: '', order: order++ }
    rows.push(record)
    return record
  }
  function callRow(event, id, name = 'tool', args = {}) {
    if (!calls.has(id)) {
      const record = row(event, 'tool')
      Object.assign(record, { id: `trace-tool-${id}`, callId: id, name, args: traceArguments(args),
        explanation: explanation(args?._approval), state: 'pending', dispatched: false, hasResult: false,
        startedAt: null, requestedSeq: event.seq })
      calls.set(id, record)
    }
    return calls.get(id)
  }
  for (const event of sorted) {
    const payload = event.payload && typeof event.payload === 'object' ? event.payload : {}
    if (internalMessagePresentation(event)) continue
    if (event.type === 'user_message') {
      if (payload.auto) continue
      turn++; lastModel = null
      row(event, 'input', plain(payload.text) || (payload.attachments?.length ? '用户附件输入' : '用户输入'))
    } else if (event.type === 'session_meta' && payload.kind === 'model_request') {
      const id = plain(payload.request_id)
      if (!id) continue
      const phase = payload.request_phase || payload.phase
      if (phase === 'start') {
        const record = row(event, 'assistant', '模型请求进行中')
        Object.assign(record, { id: `trace-model-${id}`, requestId: id, step: payload.step, state: 'running', modelRequest: true })
        requests.set(id, record); lastModel = record
      } else if (phase === 'end') {
        const record = requests.get(id) || row(event, 'assistant')
        if (!requests.has(id)) {
          Object.assign(record, { id: `trace-model-${id}`, requestId: id, step: payload.step,
            modelRequest: true, startedAt: null })
          requests.set(id, record); lastModel = record
        }
        record.state = payload.state === 'error' ? 'failed' : payload.state === 'cancelled' ? 'cancelled' : 'ok'
        record.elapsedMs = typeof payload.elapsed_ms === 'number' && Number.isFinite(payload.elapsed_ms) && payload.elapsed_ms >= 0 ? payload.elapsed_ms : null
        record.endSeq = event.seq
        record.text = '本轮模型响应未保存公开正文'
      }
    } else if (event.type === 'assistant_message') {
      const toolCalls = Array.isArray(payload.tool_calls) ? payload.tool_calls : []
      const text = plain(payload.text)
      if (!text && !toolCalls.length) continue
      const record = lastModel?.turn === turn && !lastModel.outputSeq ? lastModel : row(event, 'assistant')
      Object.assign(record, { text: text || '（仅工具调用）', outputSeq: event.seq, onlyTools: !text && !!toolCalls.length })
      for (const call of toolCalls) {
        const id = plain(call?.id), name = plain(call?.name || call?.function?.name)
        if (id) callRow(event, id, name || 'tool', argumentsOf(call.arguments ?? call.function?.arguments))
      }
    } else if (event.type === 'tool_use') {
      const call = payload.call || {}, id = plain(call.id)
      if (!id) continue
      const args = argumentsOf(call.arguments), record = callRow(event, id, plain(call.name) || 'tool', args)
      Object.assign(record, { seq: event.seq, name: plain(call.name) || record.name, args: traceArguments(args),
        explanation: explanation(payload.explanation) || record.explanation, dispatched: true, state: 'running', startedAt: timestamp(event.ts) })
    } else if (event.type === 'tool_result') {
      const id = plain(payload.call_id)
      if (!id) continue
      const record = callRow(event, id, plain(payload.name) || 'tool')
      const result = plain(payload.result)
      Object.assign(record, { result, hasResult: true, endSeq: event.seq, state: failed(result) ? 'failed' : 'ok',
        resultMissing: typeof payload.result !== 'string' })
      const end = timestamp(event.ts)
      if (record.dispatched && record.startedAt !== null && end !== null && end >= record.startedAt) record.elapsedMs = end - record.startedAt
    } else if (event.type === 'approval_request') {
      const record = calls.get(payload.call_id)
      if (record && !record.hasResult) record.state = 'waiting'
    } else if (event.type === 'approval_decided') {
      const record = calls.get(payload.call_id)
      if (record && !record.hasResult) record.state = payload.approved ? 'running' : 'cancelled'
    } else if (event.type === 'error') {
      row(event, 'error', plain(payload.message) || '发生错误').state = 'failed'
    } else if (event.type === 'done') {
      const stop = plain(payload.stop_reason)
      ended.set(turn, stop)
      const record = row(event, 'done', plain(payload.text))
      record.incomplete = incompleteCompletion(payload)
      record.state = ['cancelled', 'canceled', 'interrupted', 'user_cancel'].includes(stop) ? 'cancelled'
        : ['error', 'provider_error'].includes(stop) ? 'failed' : record.incomplete ? 'incomplete' : 'ok'
      record.stopReason = stop
    }
  }
  for (const record of rows) {
    if ((record.kind === 'tool' && !record.hasResult || record.modelRequest && record.state === 'running')
        && (record.turn !== turn || !busy || ended.has(record.turn))) {
      record.state = ['cancelled', 'canceled', 'interrupted', 'user_cancel'].includes(ended.get(record.turn)) ? 'cancelled' : 'unknown'
    }
    record.status = traceStatusLabel(record.state)
    record.searchText = [record.text, record.name, record.result, record.explanation?.purpose, record.explanation?.basis,
      JSON.stringify(record.explanation?.effects || ''), JSON.stringify(record.args || {}), record.seq, record.status].join('\n').toLocaleLowerCase()
  }
  rows.sort((left, right) => left.seq - right.seq || left.order - right.order)
  rows.forEach((record, index) => { record.index = index })
  return { rows, turns: turn, tools: calls.size, errors: rows.filter(record => record.state === 'failed').length,
    missingTimings: rows.filter(record => record.kind === 'tool' || record.kind === 'assistant').filter(record => record.elapsedMs === null).length }
}

export function filterExecutionTrace(rows, query = '') {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  return terms.length ? rows.filter(row => terms.every(term => row.searchText.includes(term))) : rows
}

/** Duration is actual model telemetry, or the observed tool call/result interval. */
export function executionTraceTimeline(rows, mode = 'calls') {
  const groups = new Map()
  for (const row of rows) {
    if (!groups.has(row.turn)) groups.set(row.turn, { turn: row.turn, groups: [{ cells: [] }] })
    groups.get(row.turn).groups[0].cells.push({ index: row.index, kind: row.kind === 'input' ? 'input' : row.kind === 'tool' ? 'tool' : 'message',
      text: row.name || row.text, isError: row.state === 'failed', startedAt: row.startedAt,
      timeSeconds: row.elapsedMs === null ? undefined : row.elapsedMs / 1000 })
  }
  return deriveTrajectoryTimeline([...groups.values()], mode === 'duration' ? 'actual' : 'sequence')
}

export function traceDuration(milliseconds) {
  if (milliseconds === null || !Number.isFinite(milliseconds)) return '耗时未记录'
  if (milliseconds < 1000) return `${Math.round(milliseconds)} ms`
  return milliseconds < 60000 ? `${(milliseconds / 1000).toFixed(1)} s` : `${Math.floor(milliseconds / 60000)} 分 ${Math.round(milliseconds % 60000 / 1000)} 秒`
}
