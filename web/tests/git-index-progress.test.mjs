import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'

const source = await readFile(new URL('../src/views/CodeView.vue', import.meta.url), 'utf8')
const handler = source.match(/function onGitChanged\(result\) \{[\s\S]*?\n\}/)[0]
function setup() {
  const accepted = [], refreshed = []
  const project = { value: { id: 'active', branch: 'main', git: { branch: 'main' } } }
  const run = new Function('project', 'indexProgress', 'onPatchesChanged', `
    const gitWorktreeActions = new Set(['checkout', 'merge', 'pull', 'stash']);
    let worktreeReadVersion = 0, fileRequest = 0;
    const fileBusy = { value: false }, pendingFileReads = new Map(), selectedSymbol = { value: null };
    const documents = { value: [{ path: 'draft.py' }] };
    ${handler}
    return onGitChanged;
  `)(project, { accept: (...args) => accepted.push(args) }, result => refreshed.push(result))
  return { run, accepted, refreshed, project }
}

test('commit tracks queued index generation without reloading editor files', () => {
  const s = setup()
  const result = { projectId: 'active', action: 'commit', worktree_changed: false,
    index_refresh: { pending: true, requested_generation: 3 } }
  s.run(result)
  assert.deepEqual(s.accepted, [['active', result]])
  assert.equal(s.refreshed.length, 0)
})

test('late Git completion from another project cannot change active index progress', () => {
  const s = setup()
  s.run({ projectId: 'previous', action: 'commit', branch: 'other', index_refresh: { pending: true } })
  assert.equal(s.accepted.length, 0)
  assert.equal(s.project.value.branch, 'main')
})

test('checkout forwards index generation through the file refresh path only once', () => {
  const s = setup()
  const progress = { pending: true, requested_generation: 4 }
  s.run({ projectId: 'active', action: 'checkout', branch: 'feature', index_refresh: progress })
  assert.equal(s.accepted.length, 0)
  assert.equal(s.refreshed.length, 1)
  assert.equal(s.refreshed[0].index_refresh, progress)
  assert.deepEqual(s.refreshed[0].paths, ['draft.py'])
  assert.equal(s.project.value.branch, 'feature')
})
