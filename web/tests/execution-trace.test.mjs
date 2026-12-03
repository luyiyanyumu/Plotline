import test from 'node:test'
import assert from 'node:assert/strict'
import { executionTraceTimeline, filterExecutionTrace, projectExecutionTrace, traceArguments, traceDuration } from '../src/lib/executionTrace.js'
import { deriveTrajectoryTimeline } from '../src/vendor/deepseek-trajectory/timeline.js'

const event = (seq, type, payload, ts = seq) => ({ seq, type, payload, ts })
const use = (seq, id, name = 'read_file', extra = {}) => event(seq, 'tool_use', {
  call: { id, name, arguments: { path: 'source.py', _approval: { purpose: 'public metadata' } } },
  explanation: { purpose: '核查上传规则', basis: '用户要求', effects: ['读取源码'], source: 'agent' }, ...extra,
})

test('projects actual chronology, tool association and public model explanation without mutating source', () => {
  const events = [event(1, 'user_message', { text: '修复上传校验' }),
    event(2, 'assistant_message', { text: '', tool_calls: [{ id: 'a', name: 'read_file', arguments: { path: 'source.py' } }],
      thinking: 'PRIVATE_THOUGHT', provider_payload: { reasoning_content: 'PRIVATE_PROTOCOL' } }),
    use(3, 'a'), event(4, 'tool_result', { call_id: 'a', name: 'read_file', result: 'source evidence' }),
    event(5, 'done', { text: '核查已完成', stop_reason: 'stop' })]
  const original = JSON.stringify(events), trace = projectExecutionTrace(events)
  assert.deepEqual(trace.rows.map(row => [row.seq, row.kind]), [[1, 'input'], [2, 'assistant'], [3, 'tool'], [5, 'done']])
  const tool = trace.rows.find(row => row.kind === 'tool')
  assert.equal(tool.explanation.purpose, '核查上传规则')
  assert.deepEqual(tool.args, { path: 'source.py' })
  assert.equal(tool.result, 'source evidence')
  assert.equal(tool.state, 'ok'); assert.equal(tool.elapsedMs, 1000)
  assert.equal(trace.rows[1].text, '（仅工具调用）')
  assert.equal(trace.rows[1].elapsedMs, null, 'Adjacent event timestamps must not be invented model duration')
  assert.doesNotMatch(JSON.stringify(trace), /PRIVATE_THOUGHT|PRIVATE_PROTOCOL|_approval/)
  assert.equal(JSON.stringify(events), original)
})

test('overlapping pages deduplicate by seq, sort log order and reject ephemeral deltas', () => {
  const start = event(1, 'user_message', { text: 'A' })
  const trace = projectExecutionTrace([event(0, 'thinking_delta', { text: 'PRIVATE' }), use(4, 'a'), start,
    event(6, 'tool_result', { call_id: 'a', result: 'ok' }), start, use(4, 'a'),
    event(2, 'user_message', { text: 'automatic notice', auto: true })])
  assert.equal(trace.rows.length, 2); assert.equal(trace.turns, 1); assert.equal(trace.tools, 1)
  assert.deepEqual(trace.rows.map(row => row.seq), [1, 4])
})

test('explicit model telemetry pairs by request id and keeps real duration and source ids', () => {
  const trace = projectExecutionTrace([event(1, 'user_message', { text: 'goal' }),
    event(2, 'session_meta', { kind: 'model_request', request_phase: 'start', request_id: 'r1', step: 1 }, 10),
    event(3, 'session_meta', { kind: 'model_request', request_phase: 'end', request_id: 'r1', state: 'completed', elapsed_ms: 1750 }, 12),
    event(4, 'assistant_message', { text: '先核查后端规则。' }, 13)])
  const assistant = trace.rows[1]
  assert.equal(trace.rows.length, 2); assert.equal(assistant.startedAt, 10000)
  assert.equal(assistant.elapsedMs, 1750); assert.equal(assistant.seq, 2)
  assert.equal(assistant.outputSeq, 4); assert.equal(assistant.text, '先核查后端规则。')
  assert.equal(executionTraceTimeline(trace.rows, 'duration').spans[1].end, 11750)
})

test('old open calls do not remain running merely because a later turn is busy', () => {
  const trace = projectExecutionTrace([event(1, 'user_message', { text: 'old' }), use(2, 'old'),
    event(3, 'done', { stop_reason: 'cancelled' }), event(4, 'user_message', { text: 'new' }), use(5, 'new')], { busy: true })
  assert.equal(trace.rows.find(row => row.callId === 'old').state, 'cancelled')
  assert.equal(trace.rows.find(row => row.callId === 'new').state, 'running')
  const idle = projectExecutionTrace([use(1, 'missing')])
  assert.equal(idle.rows[0].state, 'unknown'); assert.equal(idle.rows[0].elapsedMs, null)
})

test('a partial history page retains recorded model elapsed time without inventing its missing start', () => {
  const trace = projectExecutionTrace([event(8, 'session_meta', { kind: 'model_request', request_phase: 'end',
    request_id: 'partial', step: 3, state: 'completed', elapsed_ms: 750 }),
  event(9, 'assistant_message', { text: '公开结果' })])
  assert.equal(trace.rows.length, 1)
  assert.equal(trace.rows[0].elapsedMs, 750)
  assert.equal(trace.rows[0].startedAt, null)
  assert.equal(trace.rows[0].outputSeq, 9)
  assert.equal(executionTraceTimeline(trace.rows, 'duration'), null)
})

test('missing dispatch, empty returns, tool errors and nonzero shell results remain distinct', () => {
  const trace = projectExecutionTrace([event(1, 'tool_result', { call_id: 'orphan', name: 'read_file', result: '' }),
    use(2, 'bad'), event(3, 'tool_result', { call_id: 'bad', result: '[tool error] missing file' }),
    use(4, 'bash', 'bash'), event(5, 'tool_result', { call_id: 'bash', result: 'exit_code=2\nfailed check' })])
  const [orphan, bad, shell] = trace.rows
  assert.equal(orphan.dispatched, false); assert.equal(orphan.hasResult, true)
  assert.equal(orphan.result, ''); assert.equal(orphan.elapsedMs, null)
  assert.equal(bad.state, 'failed'); assert.equal(shell.state, 'failed'); assert.equal(trace.errors, 2)
})

test('approval waiting is visible and included in the observed tool interval', () => {
  const start = [use(1, 'a'), event(2, 'approval_request', { call_id: 'a' })]
  assert.equal(projectExecutionTrace(start, { busy: true }).rows[0].state, 'waiting')
  const completed = projectExecutionTrace([...start, event(3, 'approval_decided', { call_id: 'a', approved: true }),
    event(5, 'tool_result', { call_id: 'a', result: 'ok' })]).rows[0]
  assert.equal(completed.elapsedMs, 4000); assert.equal(completed.state, 'ok')
})

test('arguments strip nested explanation and private protocol metadata; searches only indexed public fields', () => {
  const value = { path: '<script>alert(1)</script>', nested: [{ _approval: { purpose: 'metadata' }, reasoning_content: 'SECRET', text: 'public' }] }
  assert.deepEqual(traceArguments(value), { path: '<script>alert(1)</script>', nested: [{ text: 'public' }] })
  const trace = projectExecutionTrace([use(1, 'a')])
  assert.equal(filterExecutionTrace(trace.rows, '上传 source.py').length, 1)
  assert.equal(filterExecutionTrace(trace.rows, 'unrelated').length, 0)
  assert.equal(filterExecutionTrace(trace.rows, '   ').length, 1)
})

test('call overview follows log order and marks actual inputs within equal-width slots', () => {
  const trace = projectExecutionTrace([event(1, 'user_message', { text: 'one' }), use(2, 'a'),
    event(3, 'tool_result', { call_id: 'a', result: 'ok' }), event(4, 'user_message', { text: 'two' })])
  const calls = executionTraceTimeline(trace.rows, 'calls')
  assert.deepEqual(calls.spans.map(span => span.lane), [0, 2, 0])
  assert.deepEqual(calls.spans.map(span => [span.start, span.end]), [[0, 1], [1, 2], [2, 3]])
  assert.deepEqual(calls.spans.filter(span => span.kind === 'input').map(span => [trace.rows[span.index].turn, span.start]), [[1, 0], [2, 2]])
})

test('missing times never become invented durations; invalid and reversed wall times are rejected', () => {
  const trace = projectExecutionTrace([use(2, 'a'), { ...event(4, 'tool_result', { call_id: 'a', result: 'ok' }), ts: 1 },
    { ...event(5, 'assistant_message', { text: 'legacy' }), ts: 'unknown' }])
  assert.equal(trace.rows[0].elapsedMs, null)
  const duration = executionTraceTimeline(trace.rows, 'duration')
  assert.equal(duration.spans.length, 1); assert.equal(duration.spans[0].start, duration.spans[0].end)
  assert.equal(traceDuration(null), '耗时未记录'); assert.equal(traceDuration(0), '0 ms')
})

test('adapted upstream duration projection compresses only idle gaps and preserves overlap', () => {
  const turns = [{ turn: 1, groups: [{ cells: [
    { index: 0, kind: 'tool', startedAt: 100, timeSeconds: .2 },
    { index: 1, kind: 'message', startedAt: 200, timeSeconds: .3 },
    { index: 2, kind: 'tool', startedAt: 900, timeSeconds: .1 },
  ] }] }]
  const actual = deriveTrajectoryTimeline(turns, 'actual'), compressed = deriveTrajectoryTimeline(turns, 'duration')
  assert.deepEqual(actual.spans.map(span => [span.start, span.end]), [[100, 300], [200, 500], [900, 1000]])
  assert.deepEqual(compressed.spans.map(span => [span.start, span.end]), [[100, 300], [200, 500], [500, 600]])
})

test('quiet internal boundaries and attributed runtime messages are not counted as failures or user turns', () => {
  const trace = projectExecutionTrace([event(1, 'user_message', { text: 'real request' }),
    event(2, 'error', { message: 'segment checkpoint', quiet: true, code: 'segment_boundary' }),
    event(3, 'error', { message: 'reuse read', quiet: true, code: 'repeat_tool_reminder' }),
    event(4, 'user_message', { text: 'internal', source: { kind: 'runtime-continuation' } }),
    event(5, 'error', { message: 'real provider failure', code: 'provider_error' })])
  assert.equal(trace.turns, 1); assert.equal(trace.errors, 1)
  assert.deepEqual(trace.rows.map(row => row.seq), [1, 5])
})

test('length, filtered and unknown terminal reasons never become successful completion', () => {
  for (const reason of ['length', 'content_filter', 'token_budget', 'max_turns', 'unknown_future_reason', 'tool_use']) {
    const trace = projectExecutionTrace([event(1, 'done', { stop_reason: reason })])
    assert.equal(trace.rows[0].state, 'incomplete', reason)
    assert.match(trace.rows[0].incomplete.label, /未完成/)
    assert.equal(trace.errors, 0, 'Incomplete termination is not a counted tool error')
  }
  for (const reason of ['stop', 'end_turn', undefined]) assert.equal(projectExecutionTrace([event(1, 'done', { stop_reason: reason })]).rows[0].state, 'ok')
  assert.equal(projectExecutionTrace([event(1, 'done', { stop_reason: 'canceled' })]).rows[0].state, 'cancelled')
})
