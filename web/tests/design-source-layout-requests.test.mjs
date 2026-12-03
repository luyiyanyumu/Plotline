import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, nextTick, ref } from 'vue'
import { useDesignSourceLayout } from '../src/lib/designSourceLayout.js'

test('switching local views or projects cancels stale reads including their file revisions', async () => {
  const project = ref('orders'), selected = ref(null), requests = []
  const code = {designSourceLayout: (...args) => new Promise(resolve => requests.push({args, resolve}))}
  const scope = effectScope()
  const state = scope.run(() => useDesignSourceLayout(() => project.value, selected, code))
  const settle = () => new Promise(resolve => setImmediate(resolve))
  try {
    assert.equal(requests.length, 0)
    selected.value = {id: 'list', path: 'views/orders.xml'}
    await nextTick()
    project.value = 'stock'
    selected.value = {id: 'form', path: 'views/count.xml'}
    await nextTick()
    assert.equal(requests[0].args[3].signal.aborted, true)
    assert.deepEqual(requests[1].args.slice(0, 3), ['stock', 'views/count.xml', 'form'])
    requests[1].resolve({nodes: [{label:'库存'}], revision: 'second', native: {model:'stock'}})
    await settle()
    requests[0].resolve({nodes: [{label:'旧布局'}], revision: 'first', native: {model:'old'}})
    await settle()
    assert.equal(state.revision.value, 'second')
    assert.equal(state.nodes.value[0].label, '库存')
    assert.deepEqual(state.native.value, {model:'stock'})
    assert.equal(state.loading.value, false)
    selected.value = null
    await settle()
    assert.deepEqual(state.nodes.value, [])
    assert.equal(state.revision.value, '')
    assert.equal(state.native.value, null)
  } finally {
    scope.stop()
  }
})
