import assert from 'node:assert/strict'
import test from 'node:test'
import { changeSourceLabel, finalSourceEdits, locateSourceNode, moveNeighbor, previewSourceEdits } from '../src/lib/designSourceEdits.js'

const field = (nodeId, label, moveGroup) => ({type: 'field', nodeId, label, moveGroup})
const nodes = [{type:'group', children: [field('a', '数量', 'group'), field('b', '单位', 'group'), field('c', '总计', 'another')]}]

test('moves follow original XML identities even after repeated moves and renaming', () => {
  const edits = [{node_id:'b', move:'up'}, {node_id:'a', label:'采购数量'}]
  const result = previewSourceEdits(nodes, edits)
  assert.deepEqual(result[0].children.map(item => item.label), ['单位', '采购数量', '总计'])
  assert.equal(moveNeighbor(locateSourceNode(result, 'b'), 'up'), null)
  assert.equal(moveNeighbor(locateSourceNode(result, 'a'), 'down'), null)
  assert.equal(locateSourceNode(nodes, 'a').node.label, '数量')
})

test('typing groups a continuous label edit into a single undo step', () => {
  const moved = [{node_id: 'b', move:'up'}]
  let edits = changeSourceLabel(nodes, moved, 'a', '采')
  edits = changeSourceLabel(nodes, edits, 'a', '采购数量')
  assert.deepEqual(edits, [...moved, {node_id: 'a', label:'采购数量'}])
  assert.deepEqual(changeSourceLabel(nodes, edits, 'a', '数量'), moved)
})

test('only the final label for each field is submitted, while preserving move order', () => {
  const move = {node_id:'a', move:'down'}
  const label = {node_id:'a', label:'采购数量'}
  assert.deepEqual(finalSourceEdits([{node_id:'a', label:''}, move, label]), [move, label])
})
