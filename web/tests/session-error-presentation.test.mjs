import assert from 'node:assert/strict'
import test from 'node:test'
import { sessionPresentation } from '../src/lib/sessionPresentation.js'

const message = 'DeepSeek HTTP 520：上游返回空正文'
const event = (seq, type, payload = {}) => ({ seq, type, payload })
const currentError = (seq = 2, text = message) => event(seq, 'error', { code: 'provider_error', message: text })

test('a current persisted error keeps its card and failed status without a second same-text banner', () => {
  const history = Object.freeze([Object.freeze(event(1, 'user_message', { text: 'user request' })), Object.freeze(currentError())])
  const original = JSON.stringify(history)
  const result = sessionPresentation(history, { banner: message })
  assert.equal(result.banner, '')
  assert.equal(result.label, '模型请求失败')
  assert.equal(result.state, 'error')
  assert.equal(result.historicalErrors.has(2), false, 'the current error card remains expanded')
  assert.equal(JSON.stringify(history), original, 'presentation never erases or rewrites the failure')
})

test('an unrecorded HTTP rejection or connection error retains its only visible notice', () => {
  for (const options of [{ submissionError: message }, { banner: '会话连接未获授权，请刷新页面后重试' }]) {
    const result = sessionPresentation([], options)
    assert.equal(result.banner, options.submissionError || options.banner)
  }
})

test('a different current banner or submission rejection remains visible beside an error card', () => {
  const history = [event(1, 'user_message'), currentError()]
  const independent = '无法建立会话连接'
  assert.equal(sessionPresentation(history, { banner: independent }).banner, independent)
  assert.equal(sessionPresentation(history, { banner: message, submissionError: independent }).banner, independent)
  assert.equal(sessionPresentation(history, { banner: independent, submissionError: message }).banner, message)
})

test('a new unrecorded submission failure is not collapsed solely because an outstanding card has identical text', () => {
  const result = sessionPresentation([currentError()], { banner: message, submissionError: message })
  assert.equal(result.historicalErrors.has(2), false)
  assert.equal(result.banner, message)
  assert.equal(result.state, 'error')
})

test('an identical unrecorded rejection of a new request is not hidden by an archived card', () => {
  const history = [currentError(1), event(2, 'done', { stop_reason: 'end_turn' })]
  const result = sessionPresentation(history, { banner: message, submissionError: message })
  assert.equal(result.historicalErrors.has(1), true)
  assert.equal(result.banner, message)
  assert.equal(result.state, 'error')
})

test('successful recovery archives the old card and clears its stale banner', () => {
  const history = [event(1, 'user_message'), currentError(), event(3, 'done', { stop_reason: 'end_turn' })]
  const result = sessionPresentation(history, { banner: message })
  assert.equal(result.historicalErrors.has(2), true)
  assert.equal(result.banner, '')
  assert.equal(result.state, 'idle')
  assert.equal(history[1].payload.message, message)
})

test('quiet process notes and busy notices are not current error cards for banner deduplication', () => {
  for (const payload of [{ quiet: true, message }, { code: 'busy', message }]) {
    assert.equal(sessionPresentation([event(1, 'error', payload)], { banner: message }).banner, message)
  }
})

test('a repeated current failure stays current when an identical earlier failure is archived', () => {
  const history = [currentError(1), event(2, 'done', { stop_reason: 'end_turn' }), event(3, 'user_message'), currentError(4)]
  const result = sessionPresentation(history, { banner: message })
  assert.equal(result.historicalErrors.has(1), true)
  assert.equal(result.historicalErrors.has(4), false)
  assert.equal(result.state, 'error')
  assert.equal(result.banner, '')
})

test('the default card error text also suppresses its matching banner', () => {
  assert.equal(sessionPresentation([event(1, 'error', { code: 'provider_error' })], { banner: '发生错误' }).banner, '')
})
