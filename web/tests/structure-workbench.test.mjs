import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { computed, effectScope, nextTick, reactive, ref, watch } from 'vue'
import { layoutStructure } from '../src/lib/mapLayout.js'
import { entryPath, expandToEntry, mergeDirectoryListings } from '../src/lib/structureWorkbench.js'

const dir = path => ({ name: path.split('/').at(-1) || '项目', kind: 'dir', id: 'mod:' + path, path, children: [] })
const file = path => ({ name: path.split('/').at(-1), kind: 'file', id: 'file:' + path, path })

test('disk listings attach previously unindexed files and empty directories without replacing indexed symbols', () => {
  const source = { ...file('src/code.py'), symbols: [{ id: 'sym:fn', kind: 'function', name: 'main' }] }
  const untouched = dir('other')
  const root = { ...dir(''), children: [{ ...dir('src'), children: [source] }, untouched] }
  const listings = new Map([
    ['', [dir('src'), dir('other'), dir('empty')]],
    ['src', [file('src/code.py'), file('src/notes.md')]],
    ['empty', [dir('empty/drafts')]],
  ])
  const merged = mergeDirectoryListings(root, listings)
  assert.equal(merged.children.find(node => node.path === 'other'), untouched)
  assert.equal(merged.children.find(node => node.path === 'src').children[0], source)
  const expanded = expandToEntry({ 'mod:src': true }, 'empty/drafts/body.md')
  const rows = layoutStructure({ structure: merged }, { expanded }).nodes
  assert.ok(rows.some(node => node.id === 'file:src/notes.md'))
  assert.equal(rows.find(node => node.id === 'mod:empty/drafts').hasKids, true, 'unread disk directory can be expanded')
  assert.deepEqual(root.children.map(node => node.path), ['src', 'other'])
  assert.throws(() => entryPath('src', '../replace'))
  assert.throws(() => entryPath('src', '..'))
  assert.equal(entryPath('src', '新文件.md'), 'src/新文件.md')
})

// Run the component's actual handlers, Vue watchers and lifecycle against a
// controlled model request. Responses can arrive after abort just as on a server.
function form(t, client, overrides = {}) {
  const props = reactive({ projectId: 'project', tree: 'main', sessionId: 'session', writable: true, active: true, node: dir('src'), ...overrides })
  const events = []
  let dispose
  const bindings = {
    computed, nextTick, ref, watch, entryPath, api: { code: client },
    onBeforeUnmount: callback => { dispose = callback },
    defineEmits: () => (...args) => events.push(args),
    defineProps: () => props,
  }
  const source = readFileSync(new URL('../src/components/code/StructureEntryTools.vue', import.meta.url), 'utf8')
    .match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, '')
  const scope = effectScope()
  const fields = '{ start, draft, generate, generating, cancel, create, error }'
  const state = scope.run(() => new Function(...Object.keys(bindings), source + '\nreturn ' + fields)(...Object.values(bindings)))
  t.after(() => { dispose(); scope.stop() })
  const start = (kind = 'file') => state.start(kind, { currentTarget: { focus() {} } })
  return { ...state, start, props, events }
}

test('AI fills the editable body and only explicit creation writes it to the captured directory', async t => {
  const drafts = [], writes = []
  const f = form(t, {
    draftStructureFile: async (pid, body) => { drafts.push(body); return { content: 'model text' } },
    createStructureEntry: async (pid, body) => { writes.push(body); return { path: body.path, kind: body.kind } },
  })
  await f.start()
  Object.assign(f.draft.value, { name: 'x.md', instruction: 'write a guide', content: 'initial text' })
  await f.generate()
  assert.deepEqual(drafts, [{ path: 'src/x.md', instruction: 'write a guide', content: 'initial text', tree: 'main', session_id: 'session' }])
  assert.equal(f.draft.value.content, 'model text')
  assert.equal(writes.length, 0)
  f.props.node = dir('elsewhere')
  f.draft.value.content = 'reviewed text'
  await f.create()
  assert.deepEqual(writes, [{ path: 'src/x.md', kind: 'file', tree: 'main', content: 'reviewed text' }])
  assert.deepEqual(f.events, [['created', { path: 'src/x.md', kind: 'file', projectId: 'project', tree: 'main' }]])
})

test('model failures and file conflicts preserve editable inputs for retry', async t => {
  let attempts = 0
  const f = form(t, {
    draftStructureFile: async () => { throw new Error('模型离线') },
    createStructureEntry: async (pid, { path, kind }) => {
      if (!attempts++) throw new Error('目标已存在')
      return { path, kind }
    },
  })
  await f.start()
  Object.assign(f.draft.value, { name: 'taken.txt', instruction: 'text', content: 'keep me' })
  await f.generate()
  assert.equal(f.error.value, '模型离线')
  await f.create()
  assert.equal(f.error.value, '目标已存在')
  assert.equal(f.draft.value.content, 'keep me')
  assert.equal(f.draft.value.instruction, 'text')
  f.draft.value.name = 'new.txt'
  await f.create()
  assert.equal(f.events[0][1].path, 'src/new.txt')
})

test('late AI completions cannot replace manual edits, a different draft, or a hidden panel', async t => {
  const queue = []
  const f = form(t, { draftStructureFile: (pid, payload, { signal }) => new Promise(resolve => queue.push({ resolve, signal })) })
  await f.start()
  Object.assign(f.draft.value, { name: 'note.md', instruction: 'draft a note' })
  const first = f.generate()
  f.draft.value.content = 'handwritten'
  assert.equal(queue[0].signal.aborted, true)
  const second = f.generate()
  queue[0].resolve({ content: 'stale response' })
  await first
  assert.equal(f.generating.value, true)
  assert.equal(f.draft.value.content, 'handwritten')
  await f.cancel()
  await f.start()
  f.draft.value.name = 'different.md'
  queue[1].resolve({ content: 'stale response' })
  await second
  assert.equal(f.draft.value.content, '')
  f.draft.value.instruction = 'new note'
  const third = f.generate()
  f.props.active = false
  queue[2].resolve({ content: 'stale response' })
  await third
  assert.equal(f.draft.value.content, '')
})

test('symbols and read-only trees cannot start a create, and directories never submit a body', async t => {
  const writes = []
  const f = form(t, { createStructureEntry: async (pid, body) => { writes.push(body); return body } })
  f.props.node = { kind: 'class', path: 'src/code.py' }
  await f.start()
  assert.equal(f.draft.value, null)
  f.props.node = null
  f.props.tree = 'task:isolated'
  await f.start()
  assert.equal(f.draft.value, null)
  f.props.tree = 'main'
  await f.start('dir')
  f.draft.value.name = 'empty'
  f.props.writable = false
  await f.create()
  assert.deepEqual(writes, [])
  f.props.writable = true
  await f.create()
  assert.deepEqual(writes, [{ path: 'empty', tree: 'main', kind: 'dir' }])
})
