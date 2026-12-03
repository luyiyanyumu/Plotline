import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, reactive, ref, watch } from 'vue'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { gitFailure, gitSnapshot } from '../src/lib/gitFeedback.js'
import { createDialogService } from '../src/composables/useDialog.js'

const initialStatus = () => ({ is_repo: true, branch: 'main', head: '1234567', head_sha: '123456789abcdef', changes: [], dirty: false, merge_in_progress: false, conflicts: [] })
const initialCatalog = () => ({ branches: [{ name: 'main', current: true, merged: true }, { name: 'feature', merged: true }, { name: 'unmerged', merged: false }, { name: 'other-tree', merged: true, worktree: '/other' }], remote_branches: [{ name: 'origin/main' }, { name: 'origin/feature' }] })
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done }); return { resolve, promise } }
async function setup(t, { guard, mutate } = {}) {
  const scope = effectScope(), hooks = [], calls = [], events = [], refreshes = [], guards = []
  let status = initialStatus(), catalog = initialCatalog()
  const props = reactive({ projectId: 'project-a', open: false, visible: true, initialTab: 'local', beforeWorktreeChange: async info => { guards.push(info); return guard ? guard(info) : true } })
  const source = (await readFile(new URL('../src/components/code/GitBranches.vue', import.meta.url), 'utf8')).match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*\r?\n/gm, '')
  const mutation = async (method, ...args) => { calls.push([method, ...args]); return mutate ? mutate(method, ...args) : { ok: true, ...status } }
  const bindings = { computed, nextTick, ref, watch: (...args) => scope.run(() => watch(...args)), onBeforeUnmount: hook => hooks.push(hook), defineProps: () => props, defineEmits: () => (...args) => (args[0] === 'refreshed' ? refreshes : events).push(args), gitFailure, gitSnapshot,
    api: { code: { git: async () => structuredClone(status), gitBranches: async () => structuredClone(catalog), gitBranch: (...args) => mutation('branch', ...args), gitCheckout: (...args) => mutation('checkout', ...args), gitAction: (...args) => mutation('action', ...args) } } }
  const s = scope.run(() => new Function(...Object.keys(bindings), `${source}\nreturn {load, selectTab, selectRow, begin, execute, fetchRemote, cancelForm, form, branchName, startPoint, switchAfterCreate, error, output, busy, selected, canDelete, canMerge, canSwitch, repo, catalog, merging, conflicts}`)(...Object.values(bindings)))
  t.after(() => { hooks.forEach(fn => fn()); scope.stop() })
  await s.load()
  return { s, props, calls, guards, events, refreshes, setStatus: value => { status = value }, setCatalog: value => { catalog = value } }
}

test('new branch creation captures base, switch preference and repository snapshot without implicit push', async t => {
  const { s, calls, guards, events } = await setup(t)
  await s.begin('create'); s.branchName.value = 'feature/dashboard'; s.startPoint.value = 'origin/main'; s.switchAfterCreate.value = false
  await s.execute()
  assert.deepEqual(calls, [['branch', 'project-a', 'create', { expected_branch: 'main', expected_head: '123456789abcdef', name: 'feature/dashboard', start_point: 'origin/main', switch: false }]])
  assert.equal(guards.length, 0)
  assert.equal(events[0][1].worktree_changed, false)
})

test('switching and creating-and-switching require the editor guard before any Git mutation', async t => {
  const { s, calls, guards } = await setup(t, { guard: () => { throw new Error('有未保存的编辑器草稿') } })
  await s.begin('create'); s.branchName.value = 'draft'; await s.execute()
  assert.equal(calls.length, 0); assert.match(s.error.value, /未保存/); assert.equal(s.branchName.value, 'draft')
  s.cancelForm(); s.selectRow('feature'); await s.begin('checkout'); await s.execute()
  assert.equal(calls.length, 0); assert.deepEqual(guards.map(value => value.action), ['create', 'checkout'])
})

test('remote checkout explicitly requests tracking and never uses a detached remote checkout', async t => {
  const { s, calls, events } = await setup(t)
  s.selectTab('remote'); s.selectRow('origin/feature'); await s.begin('checkout'); await s.execute()
  assert.equal(calls[0][0], 'checkout'); assert.equal(calls[0][2], 'origin/feature')
  assert.equal(calls[0][3].remote, true)
  assert.equal(events[0][1].action, 'checkout'); assert.equal(events[0][1].worktree_changed, true)
})

test('delete is unavailable for current, unmerged and other-worktree branches', async t => {
  const { s, calls } = await setup(t)
  for (const name of ['main', 'unmerged', 'other-tree']) {
    s.selectRow(name); assert.equal(s.canDelete.value, false); await s.begin('delete'); assert.equal(s.form.value, null)
  }
  s.selectRow('feature'); assert.equal(s.canDelete.value, true); await s.begin('delete'); await s.execute()
  assert.equal(calls.length, 1); assert.equal(calls[0][2], 'delete'); assert.equal(calls[0][3].name, 'feature')
})

test('rename preserves target and cancel sends no mutation', async t => {
  const { s, calls } = await setup(t)
  s.selectRow('feature'); await s.begin('rename'); s.branchName.value = 'new-name'; s.cancelForm()
  assert.equal(calls.length, 0)
  await s.begin('rename'); s.branchName.value = 'new-name'; await s.execute()
  assert.equal(calls[0][3].name, 'feature'); assert.equal(calls[0][3].new_name, 'new-name')
})

test('merge conflicts refresh the editor and expose files without retrying the merge', async t => {
  const conflict = { ...initialStatus(), ok: false, dirty: true, merge_in_progress: true, conflicts: ['src/a.js'], error_code: 'merge_conflict', message: '合并有冲突，请处理文件', output: 'CONFLICT src/a.js' }
  const { s, calls, events, setStatus } = await setup(t, { mutate: () => { setStatus(conflict); return conflict } })
  s.selectTab('remote'); await s.begin('merge'); await s.execute()
  assert.equal(calls.length, 1); assert.equal(s.form.value, null); assert.equal(s.merging.value, true)
  assert.deepEqual(s.conflicts.value, ['src/a.js']); assert.match(s.error.value, /合并有冲突/)
  assert.equal(s.output.value, 'CONFLICT src/a.js'); assert.equal(events[0][1].worktree_changed, true)
  assert.equal(s.canMerge.value, false)
  await s.begin('abort-merge'); await s.execute(); assert.equal(calls.at(-1)[2], 'abort-merge')
})

test('pending branch requests cannot be duplicated or update a new project', async t => {
  const pending = deferred()
  const { s, calls, props, events } = await setup(t, { mutate: () => pending.promise })
  props.open = true; await nextTick(); await s.load()
  await s.begin('create'); s.branchName.value = 'draft'; const saving = s.execute(); await nextTick(); await nextTick()
  assert.equal(s.busy.value, true); await s.execute(); assert.equal(calls.length, 1)
  props.projectId = 'project-b'; await nextTick()
  pending.resolve({ ...initialStatus(), ok: true, branch: 'draft' }); await saving
  assert.equal(s.repo.value.branch, 'main'); assert.equal(s.form.value, null); assert.equal(events.length, 0)
})

test('resolving stages only the selected conflict after checking saved editor content', async t => {
  const { s, calls, guards, events, setStatus } = await setup(t, { mutate: () => {
    const resolved = { ...initialStatus(), ok: true, merge_in_progress: true }
    setStatus(resolved); return resolved
  } })
  setStatus({ ...initialStatus(), merge_in_progress: true, conflicts: ['src/a.js', 'src/b.js'] }); await s.load()
  await s.begin('resolve', 'unrelated.txt'); assert.equal(s.form.value, null)
  await s.begin('resolve', 'src/a.js'); await s.execute()
  assert.deepEqual(calls, [['branch', 'project-a', 'resolve', { expected_branch: 'main', expected_head: '123456789abcdef', files: ['src/a.js'] }]])
  assert.equal(guards[0].action, 'resolve'); assert.equal(events[0][1].worktree_changed, false)
  assert.deepEqual(s.conflicts.value, [])
})

test('merge uses the exact selected ref when local and remote names overlap', async t => {
  const { s, calls, setCatalog } = await setup(t)
  setCatalog({ ...initialCatalog(), remote_branches: [{ name: 'origin/main', ref: 'refs/remotes/origin/main' }] }); await s.load()
  s.selectTab('remote'); await s.begin('merge'); await s.execute()
  assert.equal(calls[0][3].name, 'refs/remotes/origin/main')
})

test('failed creation preserves input and shows Git original output separately', async t => {
  const { s } = await setup(t, { mutate: () => ({ ok: false, message: '分支名称已存在', output: 'fatal: branch already exists' }) })
  await s.begin('create'); s.branchName.value = 'existing'; await s.execute()
  assert.equal(s.branchName.value, 'existing'); assert.equal(s.form.value.action, 'create')
  assert.equal(s.error.value, '分支名称已存在'); assert.equal(s.output.value, 'fatal: branch already exists')
})

test('Git rejection is actionable in Chinese while transcript is preserved in the confirmation', async () => {
  const raw = 'warning: unencrypted HTTP\n! [rejected] main -> main (fetch first)'
  const failure = gitFailure({ output: raw })
  assert.match(failure.message, /分支管理/); assert.equal(failure.details, raw)
  const service = createDialogService(); const pending = service.open({ onConfirm: () => { throw failure } })
  assert.equal(await service.submit(), false)
  assert.equal(service.active.value.errorDetails, raw)
  assert.equal(service.active.value.error.includes('warning'), false)
  service.cancel(); await pending
})

test('branch manager template compiles with labelled form fields and a native modal wrapper', async () => {
  const source = await readFile(new URL('../src/components/code/GitBranches.vue', import.meta.url), 'utf8')
  const { descriptor, errors } = parse(source)
  assert.deepEqual(errors, [])
  const script = compileScript(descriptor, { id: 'git-branches' })
  const template = compileTemplate({ source: descriptor.template.content, id: 'git-branches', filename: 'GitBranches.vue', compilerOptions: { bindingMetadata: script.bindings } })
  assert.deepEqual(template.errors, [])
  assert.match(source, /SettingsSubdialog/); assert.match(source, /aria-label="分支管理"/)
})
