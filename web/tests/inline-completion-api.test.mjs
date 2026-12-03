import assert from 'node:assert/strict'
import test from 'node:test'
import { api, request } from '../src/api.js'
import { MODEL_CHANGE_EVENT } from '../src/lib/modelChangeEvents.js'

function environment(t, handler) {
  const descriptors = Object.fromEntries(['fetch', 'window', 'localStorage'].map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  const values = new Map(), events = [], target = new EventTarget()
  globalThis.window = target
  globalThis.localStorage = { getItem: () => '', setItem: (key, value) => values.set(key, value) }
  globalThis.fetch = handler
  target.addEventListener(MODEL_CHANGE_EVENT, event => events.push(event.detail))
  t.after(() => {
    for (const [key, descriptor] of Object.entries(descriptors)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor)
      else delete globalThis[key]
    }
  })
  return { values, events }
}
const response = (status, data) => ({ ok: status < 400, status, headers: { get: () => null }, text: async () => JSON.stringify(data) })

test('inline endpoint keeps the caller abort signal and only sends bounded caller context', async t => {
  const controller = new AbortController()
  const payload = { path: 'sample.py', tree: 'main', prefix: 'def add(a, b):\n    ', suffix: '',
    session_id: 'owned', language: 'python', line: 2, column: 5, document_version: 3 }
  const s = environment(t, async (url, options) => {
    assert.equal(url, '/api/v1/code/projects/project%2Fid/inline-completion')
    assert.equal(options.signal, controller.signal)
    assert.equal(options.method, 'POST')
    assert.deepEqual(JSON.parse(options.body), payload)
    return response(200, { text: 'return a + b' })
  })
  assert.deepEqual(await api.code.inlineCompletion('project/id', payload, { signal: controller.signal }), { text: 'return a + b' })
  assert.equal(s.events.length, 0)
})

test('model context invalidation fires after success, never for rejected writes or credential bodies', async t => {
  let reject = true
  const s = environment(t, async () => reject ? response(422, { detail: 'fixture rejection' }) : response(200, { saved: true }))
  await assert.rejects(request('PUT', '/api/v1/settings/model', { api_key: 'synthetic-secret' }), /fixture rejection/)
  assert.equal(s.events.length, 0)
  reject = false
  await request('PUT', '/api/v1/settings/model', { api_key: 'synthetic-secret' })
  assert.equal(s.events.length, 1)
  assert.deepEqual(Object.keys(s.events[0]), ['revision'])
  assert.equal(JSON.stringify([...s.values]).includes('synthetic-secret'), false)
})
