import { pathDirs } from './mapLayout.js'

/** Real workspace entries supplement the symbol index, which omits empty directories. */
export function structureEntryId(entry) {
  return (entry.kind === 'dir' ? 'mod:' : 'file:') + entry.path
}

export function entryParent(path) {
  const lastSlash = path.lastIndexOf('/')
  return lastSlash < 0 ? '' : path.slice(0, lastSlash)
}

export function entryPath(parent, name) {
  if (!name.trim() || name === '.' || name === '..' || /[\\/:\0]/u.test(name)) {
    throw new Error('请输入单个文件或目录名称。')
  }
  return parent ? parent + '/' + name : name
}

export function expandToEntry(expanded, path) {
  const result = { ...expanded, 'mod:': true }
  for (const parent of pathDirs(path)) result['mod:' + parent] = true
  return result
}

function diskNode(entry) {
  return {
    id: structureEntryId(entry), kind: entry.kind, path: entry.path,
    name: entry.name ?? entry.path.split('/').at(-1), lang: entry.lang,
    skipped: entry.secret ? 'secret' : '', childrenUnknown: entry.kind === 'dir',
  }
}

export function mergeDirectoryListings(root, listings) {
  if (!root || !listings.size) return root
  // Only traverse directories leading to a loaded listing. Indexed nodes keep their
  // symbol data and untouched branches retain their identity across directory clicks.
  const visitedPaths = new Set()
  for (let path of listings.keys()) {
    while (!visitedPaths.has(path)) {
      visitedPaths.add(path)
      if (!path) break
      path = entryParent(path)
    }
  }
  function merge(node) {
    if (node.kind !== 'dir' || !visitedPaths.has(node.path)) return node
    const listed = listings.get(node.path)
    const children = [...(node.children || [])]
    if (listed) {
      const known = new Set(children.map(child => child.path))
      for (const entry of listed) {
        if (!known.has(entry.path)) children.push(diskNode(entry))
      }
      if (children.length !== (node.children || []).length) {
        children.sort((a, b) => (b.kind === 'dir') - (a.kind === 'dir') || a.name.localeCompare(b.name))
      }
    }
    return { ...node, childrenUnknown: !listed, children: children.map(merge) }
  }
  return merge(root)
}
