import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { computed, effectScope, nextTick, reactive, ref, watch } from 'vue'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { gitFailure, gitSnapshot } from '../src/lib/gitFeedback.js'
import { createDialogService } from '../src/composables/useDialog.js'

const status = (branch = 'main') => ({ is_repo: true, branch, head_sha: `${branch}-head`, changes: [{ path: 'main.py', status: 'M' }], dirty: false })
const catalogue = (branch = 'main') => ({ branches: [{ name: branch, merged: true }], remote_branches: [] })
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no }); return { promise, resolve, reject } }
const settle = async () => { for (let i = 0; i < 5; i++) await nextTick() }

async function mount(t, name, code = {}, onEvent = () => {}) {
  const scope = effectScope(), hooks = [], calls = [], events = [], service = createDialogService()
  const props = reactive({ projectId: 'a', visible: true, open: false, initialTab: 'local' })
  const apiCode = { git: async () => status(), gitBranches: async () => catalogue(), gitBranch: async () => ({ ok: true, ...status('feature') }), gitCommit: async () => ({ ok: true, ...status('saved') }), gitAction: async () => ({ ok: true, ...status() }), ...code }
  for (const key of Object.keys(apiCode)) { const fn = apiCode[key]; apiCode[key] = (...args) => { calls.push([key, ...args]); return fn(...args) } }
  const raw = await readFile(new URL(`../src/components/code/${name}.vue`, import.meta.url), 'utf8')
  const script = raw.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*\r?\n/gm, '')
  const bindings = { computed, ref, nextTick, watch: (...args) => scope.run(() => watch(...args)), onBeforeUnmount: hook => hooks.push(hook), defineProps: () => props, defineEmits: () => (...args) => { events.push(args); onEvent(...args) }, defineExpose() {}, gitFailure, gitSnapshot, useDialog: () => ({ open: options => service.open(options) }), api: { code: apiCode } }
  const names = name === 'SourceControl'
    ? 'load,status,branches,loading,busy,commit,message,note,noteError,lastOutput,dialogPending,run,onBranchChanged,onBranchRefreshed,checkConnection,connectionRecovery,connectionChecked,connectionSupported,connectionMode'
    : 'load,repo,catalog,loading,busy,begin,execute,branchName,selectTab,fetchRemote,error,notice,output,checkConnection,connectionRecovery,connectionChecked,connectionSupported,connectionMode,openConnectionTerminal'
  const s = scope.run(() => new Function(...Object.keys(bindings), `${script}\nreturn {${names}}`)(...Object.values(bindings)))
  const dispose = () => { hooks.forEach(fn => fn()); scope.stop() }
  t.after(dispose)
  return { s, props, calls, events, dispose, service }
}

test('SCM reads status and branches concurrently, shares pending reads and displays status first', async t => {
  const state = deferred(), list = deferred()
  const { s, calls } = await mount(t, 'SourceControl', { git: () => state.promise, gitBranches: () => list.promise })
  assert.deepEqual(calls.map(call => call[0]), ['git', 'gitBranches'])
  const first = s.load(); assert.equal(s.load(), first); assert.equal(calls.length, 2)
  state.resolve(status()); await settle()
  assert.equal(s.status.value.branch, 'main'); assert.equal(s.loading.value, true)
  list.resolve(catalogue()); await first
  assert.equal(s.branches.value[0].name, 'main'); assert.equal(s.loading.value, false)
})

test('manual refresh preserves visible results and starts a fresh read after completion', async t => {
  let pending = null
  const { s, calls } = await mount(t, 'SourceControl', { git: () => pending ? pending.promise : Promise.resolve(status()) })
  await s.load(); pending = deferred()
  const refreshing = s.load()
  assert.equal(s.status.value.branch, 'main'); assert.equal(s.branches.value.length, 1)
  pending.resolve(status('fresh')); await refreshing
  assert.equal(s.status.value.branch, 'fresh'); assert.equal(calls.filter(c => c[0] === 'git').length, 2)
})

test('project switches ignore old reads and do not join the previous project request', async t => {
  const oldState = deferred(), oldList = deferred()
  const { s, props, calls } = await mount(t, 'SourceControl', { git: pid => pid === 'a' ? oldState.promise : Promise.resolve(status('new')), gitBranches: pid => pid === 'a' ? oldList.promise : Promise.resolve(catalogue('new')) })
  props.projectId = 'b'; await settle()
  oldState.resolve(status('old')); oldList.resolve(catalogue('old')); await settle()
  assert.equal(s.status.value.branch, 'new'); assert.equal(s.branches.value[0].name, 'new')
  assert.equal(calls.filter(c => c[1] === 'b' && c[0] === 'git').length, 1)
})

test('commit reuses the returned snapshot and invalidates any read started before it', async t => {
  let delayed = null
  const { s, calls } = await mount(t, 'SourceControl', { git: () => delayed ? delayed.promise : Promise.resolve(status()) })
  await s.load(); delayed = deferred(); const previousRead = s.load()
  const count = calls.length; s.message.value = 'save'; await s.commit()
  assert.equal(s.status.value.branch, 'saved'); assert.equal(s.busy.value, '')
  assert.deepEqual(calls.slice(count).map(c => c[0]), ['gitCommit'])
  delayed.resolve(status('stale')); await previousRead
  assert.equal(s.status.value.branch, 'saved')
})

test('branch operation shares its snapshot and catalogue with the parent without duplicate reads', async t => {
  const parent = await mount(t, 'SourceControl'); await parent.s.load()
  const child = await mount(t, 'GitBranches', { gitBranches: async () => catalogue('feature') }, (event, result) => {
    if (event === 'changed') parent.s.onBranchChanged(result)
    if (event === 'refreshed') parent.s.onBranchRefreshed(result)
  })
  await child.s.load(); parent.calls.length = 0; child.calls.length = 0
  await child.s.begin('create'); child.s.branchName.value = 'feature'; await child.s.execute()
  assert.deepEqual(child.calls.map(c => c[0]), ['gitBranch', 'gitBranches'])
  assert.equal(parent.calls.length, 0)
  assert.equal(parent.s.status.value.branch, 'feature'); assert.equal(parent.s.branches.value[0].name, 'feature')
})

test('fetch refreshes branch metadata once and local/remote tabs need no network requests', async t => {
  const { s, calls } = await mount(t, 'GitBranches'); await s.load(); calls.length = 0
  s.selectTab('remote'); s.selectTab('local'); assert.equal(calls.length, 0)
  await s.fetchRemote(); assert.deepEqual(calls.map(c => c[0]), ['gitAction', 'gitBranches'])
})

test('index refresh warnings remain visible without turning successful Git changes into failures', async t => {
  const warning = 'Git 操作状态已更新，但源码索引刷新失败，请稍后刷新项目。'
  const parent = await mount(t, 'SourceControl'); await parent.s.load()
  const child = await mount(t, 'GitBranches', { gitBranch: async () => ({ ok: true, ...status('feature'), index_warning: warning }) }, (event, result) => {
    if (event === 'changed') parent.s.onBranchChanged(result)
    if (event === 'refreshed') parent.s.onBranchRefreshed(result)
  })
  await child.s.load(); await child.s.begin('create'); child.s.branchName.value = 'feature'; await child.s.execute()
  assert.match(child.s.notice.value, /新建分支完成/); assert.equal(child.s.notice.value.includes(warning), true)
  assert.equal(parent.s.note.value.includes(warning), true); assert.equal(parent.s.status.value.branch, 'feature')
  assert.equal(child.s.error.value, ''); assert.equal(parent.events.some(([event]) => event === 'error'), false)
})

test('successful commit without a snapshot shows its warning and refreshes only reads', async t => {
  const warning = 'Git 操作已完成，但状态读取失败，请刷新源代码管理。'
  let committed = false
  const { s, calls, events } = await mount(t, 'SourceControl', {
    git: async () => ({ ...status(), changes: committed ? [] : status().changes }),
    gitCommit: async () => { committed = true; return { ok: true, status_warning: warning } },
  })
  await s.load(); calls.length = 0; s.message.value = 'save'; await s.commit()
  assert.deepEqual(calls.map(call => call[0]), ['gitCommit', 'git', 'gitBranches'])
  assert.match(s.note.value, /已提交/); assert.equal(s.note.value.includes(warning), true)
  assert.equal(s.status.value.changes.length, 0); assert.equal(s.busy.value, '')
  assert.equal(events.some(([event]) => event === 'error'), false)
})

test('successful branch mutation without a snapshot shares a read-only recovery and warning with its parent', async t => {
  const warning = 'Git 操作已完成，但状态读取失败，请刷新源代码管理。'
  let created = false
  const parent = await mount(t, 'SourceControl'); await parent.s.load(); parent.calls.length = 0
  const child = await mount(t, 'GitBranches', {
    git: async () => status(created ? 'feature' : 'main'),
    gitBranches: async () => catalogue(created ? 'feature' : 'main'),
    gitBranch: async () => { created = true; return { ok: true, status_warning: warning } },
  }, (event, result) => {
    if (event === 'changed') parent.s.onBranchChanged(result)
    if (event === 'refreshed') parent.s.onBranchRefreshed(result)
  })
  await child.s.load(); child.calls.length = 0
  await child.s.begin('create'); child.s.branchName.value = 'feature'; await child.s.execute()
  assert.deepEqual(child.calls.map(call => call[0]), ['gitBranch', 'git', 'gitBranches'])
  assert.equal(parent.calls.length, 0)
  assert.equal(child.s.notice.value.includes(warning), true); assert.equal(parent.s.note.value.includes(warning), true)
  assert.equal(child.s.error.value, ''); assert.equal(parent.s.status.value.branch, 'feature')
  assert.equal(parent.s.branches.value[0].name, 'feature')
})

test('partial read failures keep useful data visible and can be retried', async t => {
  let fail = true
  const { s, events } = await mount(t, 'SourceControl', { gitBranches: async () => { if (fail) throw new Error('catalogue offline'); return catalogue() } })
  await s.load()
  assert.equal(s.status.value.branch, 'main'); assert.equal(s.loading.value, false)
  assert.equal(s.note.value, 'catalogue offline'); assert.equal(s.noteError.value, true)
  assert.equal(events.some(([event]) => event === 'error'), false)
  fail = false; await s.load(); assert.equal(s.branches.value.length, 1)
})

test('hidden SCM defers background task refreshes and refreshes without clearing results when shown', async t => {
  const { s, props, calls } = await mount(t, 'SourceControl'); await s.load(); calls.length = 0
  props.visible = false; await nextTick(); await s.load(); await s.load()
  assert.equal(calls.length, 0); assert.equal(s.status.value.branch, 'main')
  props.visible = true; await settle()
  assert.deepEqual(calls.map(call => call[0]), ['git', 'gitBranches'])
  assert.equal(s.status.value.branch, 'main')
})

test('non-repositories do not show a misleading branch-catalogue failure', async t => {
  const { s, events } = await mount(t, 'SourceControl', { git: async () => ({ is_repo: false }), gitBranches: async () => { throw new Error('not a repository') } })
  await s.load(); assert.equal(s.status.value.is_repo, false); assert.equal(events.length, 0)
})

test('a newly initialized repository accepts early branch data once fresh status arrives', async t => {
  let pending = null
  const { s } = await mount(t, 'SourceControl', { git: () => pending ? pending.promise : Promise.resolve({ is_repo: false }) })
  await s.load(); assert.equal(s.branches.value.length, 0)
  pending = deferred(); const refreshing = s.load(); await settle()
  pending.resolve(status()); await refreshing
  assert.equal(s.status.value.is_repo, true); assert.equal(s.branches.value[0].name, 'main')
})

test('late branch window data cannot replace another project or an unmounted panel', async t => {
  const { s, props, dispose } = await mount(t, 'SourceControl'); await s.load()
  props.projectId = 'b'; await settle(); await s.load()
  s.onBranchChanged({ projectId: 'a', ok: true, ...status('wrong') })
  s.onBranchRefreshed({ projectId: 'a', status: status('wrong'), catalog: catalogue('wrong') })
  assert.equal(s.status.value.branch, 'main')
  dispose(); s.onBranchRefreshed({ projectId: 'b', status: status('wrong'), catalog: catalogue('wrong') })
  assert.equal(s.status.value.branch, 'main')
})

test('SCM, branch and connection recovery templates compile', async () => {
  for (const name of ['SourceControl', 'GitBranches', 'GitConnectionRecovery']) {
    const source = await readFile(new URL(`../src/components/code/${name}.vue`, import.meta.url), 'utf8')
    const { descriptor } = parse(source), script = compileScript(descriptor, { id: name })
    const result = compileTemplate({ source: descriptor.template.content, id: name, filename: `${name}.vue`, compilerOptions: { bindingMetadata: script.bindings } })
    assert.deepEqual(result.errors, [])
  }
})

const authFailure = () => ({ ok: false, error_code: 'git_authentication', message: 'Git 连接认证失败。', output: 'fatal: Authentication failed for https://example.invalid/repository.git' })

test('Git authentication classification does not treat API 401 or local filesystem permissions as repository login failures', () => {
  assert.equal(gitFailure(authFailure()).code, 'git_authentication')
  assert.equal(gitFailure({ output: 'Permission denied (publickey).' }).code, 'git_authentication')
  assert.equal(gitFailure({ output: 'fatal: could not read Username: terminal prompts disabled' }).code, 'git_authentication')
  assert.equal(gitFailure({ message: '服务认证失败 HTTP 401', status: 401 }).code, '')
  assert.equal(gitFailure({ output: 'unable to create file .git/index.lock: Permission denied' }).code, '')
})

test('failed fetch stays in SCM with original output and does not issue a global error or automatic connection check', async t => {
  const { s, calls, events } = await mount(t, 'SourceControl', { gitAction: async () => authFailure() })
  await s.load(); calls.length = 0; await s.run('fetch')
  assert.equal(s.note.value, authFailure().message); assert.equal(s.lastOutput.value, authFailure().output)
  assert.equal(s.connectionRecovery.value, true); assert.equal(s.connectionChecked.value, false)
  assert.equal(s.connectionSupported.value, false); assert.equal(events.some(([event]) => event === 'error'), false)
  assert.deepEqual(calls.map(call => call[0]), ['gitAction'])
})

test('SCM checks then offers supported login, and successful login never replays the failed operation', async t => {
  const { s, calls } = await mount(t, 'SourceControl', {
    gitAction: async () => authFailure(),
    gitConnection: async (_pid, { interactive }) => interactive ? { ok: true, message: '远程读取权限已验证。', interactive_supported: true } : { ...authFailure(), output: undefined, interactive_supported: true },
  })
  await s.load(); await s.run('fetch'); calls.length = 0
  await s.checkConnection(true); assert.equal(calls.length, 0)
  await s.checkConnection(false)
  assert.equal(s.connectionChecked.value, true); assert.equal(s.connectionSupported.value, true)
  assert.equal(s.lastOutput.value, authFailure().output)
  await s.checkConnection(true)
  assert.deepEqual(calls.map(call => call.slice(0, 3)), [['gitConnection', 'a', { interactive: false }], ['gitConnection', 'a', { interactive: true }]])
  assert.ok(calls.every(call => call[3].signal instanceof AbortSignal))
  assert.equal(s.connectionRecovery.value, true); assert.equal(s.noteError.value, false)
  assert.match(s.note.value, /读取权限已验证/); assert.match(s.note.value, /读取成功不代表推送权限/); assert.match(s.note.value, /请重新执行原操作/)
})

test('a transient authentication failure can recover on the first read-only check without opening login', async t => {
  const { s, calls } = await mount(t, 'SourceControl', { gitAction: async () => authFailure(), gitConnection: async () => ({ ok: true, message: '当前连接可读取仓库。', interactive_supported: true }) })
  await s.load(); await s.run('fetch'); calls.length = 0; await s.checkConnection()
  assert.deepEqual(calls.map(call => call.slice(0, 3)), [['gitConnection', 'a', { interactive: false }]])
  assert.equal(s.connectionRecovery.value, true); assert.equal(s.connectionChecked.value, true); assert.equal(s.noteError.value, false)
})

test('confirmation errors have one visible owner and remain available in SCM after cancellation', async t => {
  const { s, service, events } = await mount(t, 'SourceControl', { gitAction: async () => authFailure() })
  await s.load(); const pending = s.run('push', {}, '推送当前分支？')
  assert.equal(await service.submit(), false); assert.equal(s.dialogPending.value, true)
  assert.equal(service.active.value.error, authFailure().message); assert.equal(s.connectionRecovery.value, true)
  assert.equal(events.some(([event]) => event === 'error'), false)
  service.cancel(); await pending
  assert.equal(s.dialogPending.value, false); assert.equal(s.note.value, authFailure().message)
})

for (const name of ['SourceControl', 'GitBranches']) {
  const failFetch = s => name === 'SourceControl' ? s.run('fetch') : s.fetchRemote()
  test(`${name}: connection checks reject duplicate clicks and ignore results after project changes`, async t => {
    const pending = deferred()
    const { s, props, calls } = await mount(t, name, { gitAction: async () => authFailure(), gitConnection: () => pending.promise })
    await s.load(); await failFetch(s); calls.length = 0
    const checking = s.checkConnection(); await s.checkConnection(); await s.checkConnection(true)
    assert.equal(calls.filter(call => call[0] === 'gitConnection').length, 1); assert.equal(s.connectionMode.value, 'check')
    const signal = calls.find(call => call[0] === 'gitConnection')[3].signal
    props.projectId = 'b'; await settle(); assert.equal(signal.aborted, true)
    pending.resolve({ ...authFailure(), interactive_supported: true }); await checking
    assert.equal(s.connectionRecovery.value, false); assert.equal(s.connectionSupported.value, false); assert.equal(s.connectionMode.value, '')
    assert.equal(name === 'SourceControl' ? s.note.value : s.error.value, '')
  })

  test(`${name}: unmount prevents late connection responses from updating the panel`, async t => {
    const pending = deferred()
    const { s, dispose, calls } = await mount(t, name, { gitAction: async () => authFailure(), gitConnection: () => pending.promise })
    await s.load(); await failFetch(s); const checking = s.checkConnection(); dispose()
    assert.equal(calls.find(call => call[0] === 'gitConnection')[3].signal.aborted, true)
    pending.resolve({ ok: true, message: 'stale success', interactive_supported: true }); await checking
    assert.equal(s.connectionRecovery.value, true)
    assert.notEqual(name === 'SourceControl' ? s.note.value : s.notice.value, 'stale success')
  })

  test(`${name}: an aborted old check cannot clear a newer project's pending check`, async t => {
    const oldCheck = deferred(), newCheck = deferred()
    const { s, props, events } = await mount(t, name, { gitAction: async () => authFailure(), gitConnection: pid => pid === 'a' ? oldCheck.promise : newCheck.promise })
    await s.load(); await failFetch(s); const oldTask = s.checkConnection()
    props.projectId = 'b'; await settle(); await failFetch(s); const newTask = s.checkConnection()
    oldCheck.reject(Object.assign(new Error('cancelled'), { name: 'AbortError' })); await oldTask
    assert.equal(s.connectionMode.value, 'check'); assert.ok(s.busy.value)
    assert.equal(events.some(([event]) => event === 'error'), false)
    newCheck.resolve({ ok: true, message: '读取成功', interactive_supported: true }); await newTask
    assert.equal(s.connectionMode.value, ''); assert.ok(!s.busy.value)
    assert.equal(s.connectionRecovery.value, true)
  })

  test(`${name}: service authentication errors are local and never offer Git login`, async t => {
    const { s, calls, events } = await mount(t, name, { gitAction: async () => { throw Object.assign(new Error('服务认证失败 HTTP 401'), { status: 401 }) } })
    await s.load(); await failFetch(s); await s.checkConnection()
    assert.equal(s.connectionRecovery.value, false); assert.equal(s.connectionSupported.value, false)
    assert.equal(calls.some(call => call[0] === 'gitConnection'), false); assert.equal(events.some(([event]) => event === 'error'), false)
  })
}

test('branch manager offers the same connection recovery and respects unavailable interactive login', async t => {
  let support = false
  const { s, calls, events } = await mount(t, 'GitBranches', { gitAction: async () => authFailure(), gitConnection: async (_pid, { interactive }) => interactive ? { ok: true, message: '远程读取权限已验证。' } : { ...authFailure(), interactive_supported: support } })
  await s.load(); await s.fetchRemote(); calls.length = 0
  await s.checkConnection(); await s.checkConnection(true)
  assert.equal(s.connectionChecked.value, true); assert.equal(s.connectionSupported.value, false); assert.equal(calls.length, 1)
  s.openConnectionTerminal(); assert.equal(events.some(([event]) => event === 'open-terminal'), true)
  support = true; await s.checkConnection(); await s.checkConnection(true)
  assert.equal(s.error.value, ''); assert.match(s.notice.value, /请重新执行原操作/)
  assert.match(s.notice.value, /读取成功不代表推送权限/); assert.equal(s.connectionRecovery.value, true)
  assert.equal(calls.some(call => ['gitAction', 'gitBranch', 'gitCheckout'].includes(call[0])), false)
})
