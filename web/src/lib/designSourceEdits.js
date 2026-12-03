export const sourceEditorKey = Symbol('source-layout-editor')
export const maxSourceEdits = 512

export function locateSourceNode(nodes, id) {
  if (!id) return null
  for (const node of nodes) {
    if (node.nodeId === id) return {node, siblings: nodes}
    if (node.children) {
      const found = locateSourceNode(node.children, id)
      if (found) return found
    }
  }
  return null
}

export function moveNeighbor(location, direction) {
  if (!location?.node.moveGroup) return null
  const {node, siblings} = location
  const movable = siblings.filter(sibling => sibling.moveGroup === node.moveGroup)
  return movable[movable.indexOf(node) + (direction === 'up' ? -1 : 1)] || null
}

export function previewSourceEdits(nodes, edits) {
  if (!edits.length) return nodes
  const result = JSON.parse(JSON.stringify(nodes))
  for (const edit of edits) {
    const location = locateSourceNode(result, edit.node_id)
    if (!location) continue
    const {node, siblings} = location
    if (typeof edit.label === 'string') node.label = edit.label
    else if (edit.move === 'up' || edit.move === 'down') {
      const other = moveNeighbor(location, edit.move)
      if (!other) continue
      const from = siblings.indexOf(node), to = siblings.indexOf(other)
      siblings[from] = other
      siblings[to] = node
    }
  }
  return result
}

// A continuous edit to one label constitutes one undo step. Returning to its
// previous value removes that step, even if other nodes already have edits.
export function changeSourceLabel(nodes, edits, id, value) {
  const next = [...edits]
  if (next.at(-1)?.node_id === id && Object.hasOwn(next.at(-1), 'label')) next.pop()
  const original = locateSourceNode(previewSourceEdits(nodes, next), id)
  if (original && original.node.label !== value) next.push({node_id: id, label: value})
  return next
}

// Moves use source identities and do not depend on intermediate field labels.
// This also lets an unfinished label be corrected after editing another node.
export function finalSourceEdits(edits) {
  const lastLabel = new Map()
  for (const [index, edit] of edits.entries()) {
    if (typeof edit.label === 'string') lastLabel.set(edit.node_id, index)
  }
  return edits.filter((edit, index) => !Object.hasOwn(edit, 'label') || lastLabel.get(edit.node_id) === index)
}
