import assert from 'node:assert/strict'
import test from 'node:test'
import { isModelMutation, MODEL_CHANGE_EVENT, MODEL_REVISION_KEY, notifyModelMutation } from '../src/lib/modelChangeEvents.js'

test('only successful model-writing routes invalidate inline model context', () => {
  for (const [method, path] of [
    ['PUT', '/api/v1/settings/model'], ['PUT', '/api/v1/sessions/example/model'],
    ['POST', '/api/v1/model-profiles'], ['PUT', '/api/v1/model-profiles/profile'],
    ['DELETE', '/api/v1/model-profiles/profile'], ['POST', '/api/v1/model-profiles/profile/activate'],
    ['PUT', '/api/v1/model-profiles/profile/models'], ['POST', '/api/v1/model-profiles/profile/models/reset'],
  ]) assert.equal(isModelMutation(method, path), true, path)
  for (const [method, path] of [
    ['GET', '/api/v1/settings/model'], ['POST', '/api/v1/model-profiles/probe'],
    ['GET', '/api/v1/sessions/example/models'], ['POST', '/api/v1/code/projects/example/inline-completion'],
    ['PUT', '/api/v1/settings/editor'],
  ]) assert.equal(isModelMutation(method, path), false, path)
})

test('revision events carry no connection body and still fire when storage is unavailable', t => {
  const descriptors = Object.fromEntries(['window', 'localStorage'].map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  const values = new Map(), target = new EventTarget(), received = []
  globalThis.window = target
  globalThis.localStorage = { setItem: (key, value) => values.set(key, value) }
  t.after(() => {
    for (const [key, descriptor] of Object.entries(descriptors)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor)
      else delete globalThis[key]
    }
  })
  target.addEventListener(MODEL_CHANGE_EVENT, event => received.push(event.detail))
  notifyModelMutation('PUT', '/api/v1/settings/model')
  assert.equal(values.size, 1)
  assert.equal(typeof values.get(MODEL_REVISION_KEY), 'string')
  assert.deepEqual(Object.keys(received[0]), ['revision'])
  globalThis.localStorage.setItem = () => { throw new Error('quota') }
  notifyModelMutation('PUT', '/api/v1/sessions/example/model')
  assert.equal(received.length, 2)
})
