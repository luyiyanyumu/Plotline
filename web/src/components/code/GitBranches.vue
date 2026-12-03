<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../../api.js'
import { gitFailure, gitSnapshot } from '../../lib/gitFeedback.js'
import SettingsSubdialog from '../ui/SettingsSubdialog.vue'
import UiIcon from '../ui/UiIcon.vue'
import GitConnectionRecovery from './GitConnectionRecovery.vue'

const props = defineProps({
  projectId: { type: String, required: true }, open: Boolean,
  visible: { type: Boolean, default: true }, initialTab: { type: String, default: 'local' },
  beforeWorktreeChange: { type: Function, default: null },
})
const emit = defineEmits(['close', 'changed', 'refreshed', 'open-file', 'open-terminal'])
const repo = ref(null), catalog = ref({ branches: [], remote_branches: [] })
const tab = ref('local'), query = ref(''), selectedName = ref('')
const loading = ref(false), busy = ref(false), error = ref(''), output = ref(''), notice = ref('')
const form = ref(null), branchName = ref(''), startPoint = ref('HEAD'), switchAfterCreate = ref(true)
const actionPanel = ref(null), nameInput = ref(null), cancelButton = ref(null)
const connectionRecovery = ref(false), connectionChecked = ref(false), connectionSupported = ref(false), connectionMode = ref('')
let disposed = false, epoch = 0, requestId = 0
let pendingLoad = null
let connectionController = null
function cancelConnection() { const controller = connectionController; connectionController = null; controller?.abort() }
const current = (pid, version) => !disposed && props.projectId === pid && epoch === version
const localBranches = computed(() => catalog.value.branches || [])
const remoteBranches = computed(() => catalog.value.remote_branches || [])
const allRows = computed(() => tab.value === 'remote' ? remoteBranches.value : localBranches.value)
const rows = computed(() => allRows.value.filter(row => `${row.name} ${row.subject || ''}`.toLocaleLowerCase().includes(query.value.trim().toLocaleLowerCase())))
const selected = computed(() => allRows.value.find(row => row.name === selectedName.value) || null)
const merging = computed(() => !!repo.value?.merge_in_progress || !!catalog.value.merge_in_progress)
const conflicts = computed(() => repo.value?.conflicts || catalog.value.conflicts || [])
const detached = computed(() => !!catalog.value.detached || repo.value?.branch === 'HEAD')
const blocked = computed(() => loading.value || busy.value)
const selectedCurrent = computed(() => tab.value === 'local' && selected.value?.name === repo.value?.branch)
const takenElsewhere = computed(() => !!selected.value?.worktree && !selectedCurrent.value)
const canSwitch = computed(() => !!selected.value && !selectedCurrent.value && !takenElsewhere.value && !merging.value && !blocked.value)
const canMerge = computed(() => !!selected.value && !selectedCurrent.value && !merging.value && !detached.value && !blocked.value)
const canDelete = computed(() => !!selected.value && tab.value === 'local' && !selectedCurrent.value && !takenElsewhere.value && selected.value.merged === true && !merging.value && !blocked.value)
const deleteReason = computed(() => selectedCurrent.value ? '当前分支不能删除' : takenElsewhere.value ? '分支正在其他工作区使用' : selected.value?.merged !== true ? '此分支还有未合并到当前分支的提交' : '只删除本地分支，远程分支保持不变')
const actionLabels = { create: '新建分支', checkout: '切换分支', rename: '重命名分支', delete: '删除本地分支', merge: '合并分支', resolve: '标记已解决', 'abort-merge': '中止合并' }
function operationMessage(result, fallback) {
  return [result.message || fallback, result.status_warning, result.index_warning].filter(Boolean).join('；')
}
function clearFailure() {
  error.value = ''; output.value = ''; connectionRecovery.value = false
  connectionChecked.value = false; connectionSupported.value = false
}
function showFailure(failure) {
  error.value = failure.message || 'Git 操作未完成，请查看原始输出后重试。'
  output.value = failure.details || ''; connectionRecovery.value = failure.code === 'git_authentication'
  connectionChecked.value = false; connectionSupported.value = false
}
async function checkConnection(interactive = false) {
  if (busy.value || disposed || !connectionRecovery.value || (interactive && !connectionSupported.value)) return
  const pid = props.projectId, version = epoch
  const controller = new AbortController(); connectionController = controller
  const valid = () => current(pid, version) && connectionController === controller
  connectionMode.value = interactive ? 'login' : 'check'; busy.value = true; notice.value = ''
  try {
    const result = await api.code.gitConnection(pid, { interactive }, { signal: controller.signal })
    if (!valid()) return
    connectionChecked.value = true; connectionSupported.value = result.interactive_supported === true
    if (result.ok) {
      error.value = ''; output.value = ''; connectionRecovery.value = true
      notice.value = `${result.message || '远程读取权限已验证。'} 读取成功不代表推送权限，请重新执行原操作；未自动拉取或推送。`
    } else {
      error.value = gitFailure(result).message; output.value = result.output || output.value; connectionRecovery.value = true
    }
  } catch (failure) { if (valid() && !controller.signal.aborted && failure.name !== 'AbortError') showFailure(failure) }
  finally { if (valid()) { busy.value = false; connectionMode.value = ''; connectionController = null } }
}
function openConnectionTerminal() { if (!busy.value) { emit('open-terminal'); emit('close') } }
const targets = computed(() => [
  { label: '当前提交', values: [{ name: 'HEAD' }] },
  { label: '本地分支', values: localBranches.value },
  { label: '远程分支', values: remoteBranches.value },
])

function invalidateLoad() { requestId++; pendingLoad = null; loading.value = false }
function acceptStatus(result) {
  const snapshot = result?.is_repo !== undefined ? result : result?.status
  if (snapshot?.is_repo === undefined) return null
  repo.value = snapshot
  return snapshot
}
function load({ snapshot } = {}) {
  if (disposed) return Promise.resolve()
  if (pendingLoad) return pendingLoad
  const pid = props.projectId, version = epoch, id = ++requestId
  const valid = () => current(pid, version) && id === requestId
  loading.value = true
  const statusRead = (snapshot ? Promise.resolve(snapshot) : api.code.git(pid))
    .then(status => { if (valid()) acceptStatus(status) })
  const catalogRead = api.code.gitBranches(pid).then(list => { if (valid()) catalog.value = list })
  pendingLoad = Promise.allSettled([statusRead, catalogRead]).then(results => {
    if (!valid()) return
    const failure = results.find(result => result.status === 'rejected')
    if (failure) showFailure(failure.reason)
    if (!allRows.value.some(row => row.name === selectedName.value)) {
      const preferred = tab.value === 'remote' ? (repo.value?.upstream || `origin/${repo.value?.branch}`) : repo.value?.branch
      selectedName.value = allRows.value.find(row => row.name === preferred)?.name || allRows.value[0]?.name || ''
    }
    // The containing SCM panel consumes this same read instead of issuing its
    // own duplicate status/catalogue requests after every branch operation.
    if (!failure) emit('refreshed', { projectId: pid, status: repo.value, catalog: catalog.value })
  }).finally(() => { if (valid()) { loading.value = false; pendingLoad = null } })
  return pendingLoad
}
function selectTab(value) {
  tab.value = value; query.value = ''; form.value = null; clearFailure()
  const preferred = value === 'remote' ? (repo.value?.upstream || `origin/${repo.value?.branch}`) : repo.value?.branch
  selectedName.value = allRows.value.find(row => row.name === preferred)?.name || allRows.value[0]?.name || ''
}
function selectRow(name) { selectedName.value = name; form.value = null; clearFailure() }
async function begin(action, path = '') {
  if (blocked.value || !repo.value) return
  const row = selected.value
  if (!['create', 'abort-merge', 'resolve'].includes(action) && !row) return
  if (action === 'resolve' && !conflicts.value.includes(path)) return
  if (action === 'delete' && !canDelete.value) return
  if (action === 'merge' && !canMerge.value) return
  if (action === 'checkout' && !canSwitch.value) return
  if (merging.value && !['abort-merge', 'resolve'].includes(action)) return
  form.value = { action, name: row?.name || '', path, ref: row?.ref || row?.name || '', remote: tab.value === 'remote', pid: props.projectId, epoch, ...gitSnapshot(repo.value) }
  branchName.value = action === 'rename' ? row.name : ''
  startPoint.value = 'HEAD'
  switchAfterCreate.value = true
  clearFailure(); notice.value = ''
  await nextTick()
  actionPanel.value?.scrollIntoView?.({ block: 'nearest' })
  if (['create', 'rename'].includes(action)) { nameInput.value?.focus({ preventScroll: true }); nameInput.value?.select() }
  else cancelButton.value?.focus({ preventScroll: true })
}
function cancelForm() { if (!busy.value) { form.value = null; clearFailure() } }
function close() { if (!busy.value) emit('close') }

async function execute() {
  if (busy.value || !form.value) return
  const choice = { ...form.value }, { action, pid, epoch: version } = choice
  if (!current(pid, version)) return
  const worktreeChanged = ['checkout', 'merge', 'abort-merge'].includes(action) || (action === 'create' && switchAfterCreate.value)
  clearFailure(); notice.value = ''
  const payload = { expected_branch: choice.expected_branch, expected_head: choice.expected_head }
  if (action === 'create') Object.assign(payload, { name: branchName.value.trim(), start_point: startPoint.value, switch: switchAfterCreate.value })
  else if (action === 'rename') Object.assign(payload, { name: choice.name, new_name: branchName.value.trim() })
  else if (action === 'resolve') Object.assign(payload, { files: [choice.path] })
  else if (action !== 'abort-merge') Object.assign(payload, { name: action === 'merge' ? choice.ref : choice.name })
  if (['create', 'rename'].includes(action) && !(payload.new_name || payload.name)) { error.value = '请输入分支名称'; return }
  busy.value = true
  let mutationSnapshot = null
  try {
    if (worktreeChanged || action === 'resolve') {
      const allowed = await props.beforeWorktreeChange?.({ action, projectId: pid })
      if (allowed === false) throw new Error('请先保存编辑器中未保存的内容，再操作分支。')
    }
    if (!current(pid, version)) return
    const result = action === 'checkout'
      ? await api.code.gitCheckout(pid, choice.name, { remote: choice.remote, ...payload })
      : await api.code.gitBranch(pid, action, payload)
    if (!current(pid, version)) return
    invalidateLoad()
    mutationSnapshot = acceptStatus(result)
    // Conflicts change files too. Refresh editor/tree even though merge did not finish.
    if (result.ok || result.merge_in_progress) emit('changed', { ...result, projectId: pid, action, worktree_changed: worktreeChanged })
    if (!result.ok) {
      if (result.merge_in_progress) form.value = null
      throw gitFailure(result)
    }
    form.value = null
    notice.value = operationMessage(result, `${actionLabels[action]}完成`)
    if (action === 'create') { tab.value = 'local'; selectedName.value = payload.name }
    if (action === 'rename') selectedName.value = payload.new_name
    await load({ snapshot: mutationSnapshot })
  } catch (e) {
    if (current(pid, version)) {
      showFailure(e)
      // Read back current state before another attempt; never replay a mutation.
      await load({ snapshot: mutationSnapshot })
      if (current(pid, version) && form.value) {
        const snapshot = gitSnapshot(repo.value)
        if (snapshot.expected_branch !== choice.expected_branch || snapshot.expected_head !== choice.expected_head) form.value = null
      }
    }
  } finally { if (current(pid, version)) busy.value = false }
}
async function fetchRemote() {
  if (blocked.value) return
  const pid = props.projectId, version = epoch
  busy.value = true; clearFailure(); notice.value = ''
  try {
    const result = await api.code.gitAction(pid, 'fetch')
    if (!current(pid, version)) return
    if (!result.ok) throw gitFailure(result)
    invalidateLoad()
    const snapshot = acceptStatus(result)
    notice.value = operationMessage(result, '远程分支信息已更新')
    emit('changed', { ...result, projectId: pid, action: 'fetch', worktree_changed: false })
    await load({ snapshot })
  } catch (e) { if (current(pid, version)) showFailure(e) }
  finally { if (current(pid, version)) busy.value = false }
}
watch(() => props.projectId, () => { epoch++; cancelConnection(); invalidateLoad(); repo.value = null; catalog.value = { branches: [], remote_branches: [] }; form.value = null; busy.value = false; clearFailure(); connectionMode.value = ''; notice.value = ''; if (props.open) void load() })
watch(() => props.open, open => { if (open) { tab.value = props.initialTab; query.value = ''; form.value = null; clearFailure(); notice.value = ''; void load() } }, { immediate: true })
onBeforeUnmount(() => { disposed = true; cancelConnection() })
</script>

<template>
  <SettingsSubdialog class="git-branch-modal" :open="open" :visible="visible" :busy="busy" :width="760" aria-label="分支管理" @close="close">
    <div class="branch-window">
      <header class="branch-window-header"><div><UiIcon name="git-branch" :size="19" /><h2>分支管理</h2></div><button class="icon-button" aria-label="关闭分支管理" :disabled="busy" @click="close"><UiIcon name="close" :size="18" /></button></header>
      <div class="branch-current"><span>当前分支</span><strong class="mono">{{ detached ? '分离 HEAD' : repo?.branch || '读取中…' }}</strong><span v-if="repo?.ahead || repo?.behind" class="branch-tracking">↑ {{ repo?.ahead || 0 }} 待推送 · ↓ {{ repo?.behind || 0 }} 待同步</span><span v-if="repo?.dirty" class="tag warning">有未提交改动</span></div>
      <div class="branch-window-body">
        <div v-if="merging" class="merge-state" role="status"><strong>合并尚未完成</strong><p>{{ conflicts.length ? `有 ${conflicts.length} 个冲突文件。打开文件处理并保存，再标记为已解决，最后到 Git 面板提交。` : '冲突已处理，可以回到 Git 面板提交这次合并。' }}</p><ul v-if="conflicts.length"><li v-for="path in conflicts" :key="path"><button class="conflict-file" :disabled="busy" @click="emit('open-file', path); close()"><UiIcon name="file-code" :size="14" />{{ path }}</button><button :disabled="blocked" :aria-label="`标记已解决 ${path}`" @click="begin('resolve', path)">标记已解决</button></li></ul><button :disabled="blocked" @click="begin('abort-merge')">中止本次合并</button></div>
        <p v-if="notice" class="branch-feedback success" role="status"><UiIcon name="check" :size="15" />{{ notice }}</p>
        <div v-if="error" class="branch-feedback failure" role="alert"><p>{{ error }}</p><details v-if="output"><summary>查看 Git 原始输出</summary><pre>{{ output }}</pre></details><button v-if="!repo" :disabled="blocked" @click="load">重新读取</button></div>
        <GitConnectionRecovery v-if="connectionRecovery" :disabled="busy" :pending="connectionMode" :checked="connectionChecked" :interactive-supported="connectionSupported" @check="checkConnection" @open-terminal="openConnectionTerminal" />
        <div class="branch-tools"><div class="branch-tabs" role="group" aria-label="分支范围"><button :aria-pressed="tab === 'local'" :disabled="busy" @click="selectTab('local')">本地 <span>{{ localBranches.length }}</span></button><button :aria-pressed="tab === 'remote'" :disabled="busy" @click="selectTab('remote')">远程 <span>{{ remoteBranches.length }}</span></button></div><span class="spacer" /><button :disabled="blocked" title="从服务器获取最新分支，不修改工作区文件" @click="fetchRemote"><UiIcon name="refresh" :size="14" />获取远程</button><button class="primary" :disabled="blocked || merging || !repo?.is_repo" @click="begin('create')"><UiIcon name="plus" :size="14" />新建分支</button></div>
        <label class="branch-search"><UiIcon name="search" :size="15" /><input v-model="query" aria-label="搜索分支" placeholder="搜索分支名或提交说明…" :disabled="busy" autofocus /></label>
        <p v-if="tab === 'remote'" class="branch-hint">显示最近获取的远程分支；“获取远程”可更新列表。切换远程分支会创建对应的本地跟踪分支。</p>
        <div class="branch-list" aria-label="分支列表" :aria-busy="loading">
          <p v-if="loading && !repo" class="branch-empty" role="status">正在读取分支…</p>
          <button v-for="row in rows" :key="row.name" class="branch-row" :class="{ selected: selectedName === row.name }" :aria-pressed="selectedName === row.name" :disabled="busy" @click="selectRow(row.name)"><UiIcon :name="tab === 'remote' ? 'globe' : 'git-branch'" :size="16" /><span class="branch-row-copy"><strong class="mono">{{ row.name }}</strong><small>{{ row.subject || row.upstream || '暂无提交说明' }}</small></span><span v-if="tab === 'local' && row.name === repo?.branch" class="tag">当前</span><span v-else-if="row.worktree" class="tag warning">其他工作区</span><code v-if="row.head" class="commit-hash">{{ row.head.slice(0, 7) }}</code></button>
          <p v-if="!loading && !rows.length" class="branch-empty">{{ query ? '没有匹配的分支' : tab === 'remote' ? '还没有远程分支，可先获取远程信息。' : '还没有本地分支，请先完成首次提交。' }}</p>
        </div>
        <section v-if="form" ref="actionPanel" class="branch-action" :aria-label="actionLabels[form.action]">
          <h3>{{ actionLabels[form.action] }}</h3>
          <form @submit.prevent="execute">
            <template v-if="form.action === 'create' || form.action === 'rename'"><label for="git-branch-name">{{ form.action === 'rename' ? '新的分支名称' : '分支名称' }}</label><input id="git-branch-name" ref="nameInput" v-model="branchName" class="mono" autocomplete="off" spellcheck="false" maxlength="240" placeholder="例如 feature/stock-dashboard" :disabled="busy" /></template>
            <template v-if="form.action === 'create'"><label for="git-branch-start">从哪里创建</label><select id="git-branch-start" v-model="startPoint" :disabled="busy"><optgroup v-for="group in targets" :key="group.label" :label="group.label"><option v-for="row in group.values" :key="row.name" :value="row.ref || row.name">{{ row.name === 'HEAD' ? `当前提交 (${repo?.branch || 'HEAD'})` : row.name }}</option></optgroup></select><label class="switch-after"><input v-model="switchAfterCreate" type="checkbox" :disabled="busy" />创建后切换到新分支</label></template>
            <p v-else-if="form.action === 'rename'" class="action-description">将本地 <b>{{ form.name }}</b> 重命名，远程分支名称不变。</p>
            <p v-else-if="form.action === 'checkout'" class="action-description">从 <b>{{ form.expected_branch }}</b> 切换到 <b>{{ form.name }}</b>。{{ form.remote ? '将创建本地跟踪分支。' : '' }}工作区文件将随分支更新。</p>
            <p v-else-if="form.action === 'merge'" class="action-description">将 <b>{{ form.name }}</b> 合并到当前分支 <b>{{ form.expected_branch }}</b>，保留双方提交。合并成功后可在 Git 面板推送。</p>
            <p v-else-if="form.action === 'delete'" class="action-description">删除本地分支 <b>{{ form.name }}</b>。仅允许删除已合并、且没有被工作区使用的分支。</p>
            <p v-else-if="form.action === 'resolve'" class="action-description">把 <b>{{ form.path }}</b> 已保存的解决结果加入暂存区。请先在编辑器中处理并保存冲突内容。</p>
            <p v-else class="action-description">恢复到本次合并开始前的状态，放弃这次冲突处理中的文件修改。</p>
            <div class="branch-action-footer"><button ref="cancelButton" type="button" :disabled="busy" @click="cancelForm">取消</button><button type="submit" class="primary" :class="{ danger: ['delete', 'abort-merge'].includes(form.action) }" :disabled="busy">{{ busy ? '正在执行…' : actionLabels[form.action] }}</button></div>
          </form>
        </section>
        <section v-else-if="selected" class="branch-selection" aria-label="选中分支操作"><div><strong class="mono">{{ selected.name }}</strong><p v-if="selected.upstream">跟踪 {{ selected.upstream }}</p><p v-if="selected.worktree && !selectedCurrent" class="path">正在使用 {{ selected.worktree }}</p></div><div class="branch-selection-actions"><button :disabled="!canSwitch" @click="begin('checkout')">{{ tab === 'remote' ? '跟踪并切换' : '切换' }}</button><button :disabled="!canMerge" @click="begin('merge')">合并到当前分支</button><button v-if="tab === 'local'" :disabled="blocked || merging || takenElsewhere" @click="begin('rename')">重命名</button><button v-if="tab === 'local'" :disabled="!canDelete" :title="deleteReason" @click="begin('delete')">删除</button></div><p v-if="tab === 'local' && !canDelete" class="branch-hint">{{ deleteReason }}</p></section>
      </div>
      <footer class="branch-window-footer"><span>{{ busy ? '正在执行 Git 操作，请稍候…' : '先保存并提交改动，再切换或合并分支。' }}</span><button :disabled="busy" @click="close">关闭</button></footer>
    </div>
  </SettingsSubdialog>
</template>

<style scoped>
.git-branch-modal { overflow: hidden; }
.branch-window { display: flex; flex-direction: column; max-height: min(820px, calc(90vh - 2px), calc(100dvh - 34px)); min-width: 0; background: var(--panel); }
.branch-row strong, .conflict-file { white-space: normal; }
button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 32px; padding: 6px 10px; font-size: 12px; border-radius: 6px; }
.branch-window-header { display: flex; align-items: center; justify-content: space-between; padding: 16px 20px; border-bottom: 1px solid var(--border); flex: none; }
.branch-window-header > div { display: flex; align-items: center; gap: 10px; }.branch-window-header svg { color: var(--muted); }
h2 { margin: 0; font-size: 16px; font-weight: 650; }.icon-button { background: transparent; border: 0; width: 30px; padding: 0; }
.branch-current { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 13px 20px; font-size: 12px; border-bottom: 1px solid var(--border); flex: none; }.branch-current > span:first-child { color: var(--muted); }.branch-current strong { overflow-wrap: anywhere; }.branch-tracking { margin-left: auto; color: var(--muted); font-size: 11px; }
.branch-window-body { min-height: 0; overflow: auto; padding: 16px 20px 20px; overscroll-behavior: contain; }
.branch-tools { display: flex; align-items: center; gap: 8px; margin-bottom: 13px; }.spacer { flex: 1; }.branch-tabs { display: flex; gap: 3px; }.branch-tabs button { border: 0; background: transparent; color: var(--muted); }.branch-tabs button[aria-pressed=true] { color: var(--accent); background: var(--accent-soft); }.branch-tabs span { font-size: 10px; }
.branch-search { display: flex; align-items: center; gap: 8px; border: 1px solid var(--border-strong); border-radius: 6px; padding: 0 10px; color: var(--muted); }.branch-search:focus-within { border-color: var(--accent); }.branch-search input { flex: 1; min-width: 0; border: 0; box-shadow: none; outline: none; font-size: 12px; min-height: 34px; background: transparent; }
.branch-list { min-height: 100px; max-height: 248px; overflow-y: auto; margin: 12px 0 0; border: 1px solid var(--border); border-radius: 7px; }
.branch-row { display: flex; width: 100%; gap: 10px; text-align: left; border: 0; border-bottom: 1px solid var(--border); padding: 11px 12px; border-radius: 0; background: var(--panel); color: var(--muted); }.branch-row:last-child { border-bottom: 0; }.branch-row:hover { background: var(--hover); }.branch-row.selected { background: var(--accent-soft); color: var(--accent); }
.branch-row-copy { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1; }.branch-row strong { font-size: 12px; font-weight: 550; color: var(--text); overflow-wrap: anywhere; }.branch-row small { font-size: 11px; color: var(--muted); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }.tag { font-size: 10px; color: var(--accent); background: var(--accent-soft); padding: 3px 6px; border-radius: 4px; flex: none; }.tag.warning { color: var(--warn); background: var(--warn-soft); }.commit-hash { font-size: 10px; color: var(--muted); }
.branch-empty { color: var(--muted); padding: 14px; font-size: 12px; line-height: 1.7; }.branch-hint { color: var(--muted); font-size: 11px; line-height: 1.7; margin: 10px 0; }
.branch-selection { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--border); }.branch-selection strong { font-size: 12px; overflow-wrap: anywhere; }.branch-selection p { font-size: 11px; color: var(--muted); margin: 5px 0 0; overflow-wrap: anywhere; }.branch-selection-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
.branch-action { margin-top: 18px; padding-top: 17px; border-top: 1px solid var(--border); }.branch-action h3 { margin: 0 0 16px; font-size: 14px; }.branch-action form { display: grid; gap: 10px; }.branch-action label { color: var(--text-2); font-size: 12px; }.branch-action input:not([type=checkbox]), .branch-action select { width: 100%; min-width: 0; min-height: 34px; font-size: 12px; border-radius: 6px; }.switch-after { display: flex; align-items: center; gap: 8px; }.action-description { margin: 0; font-size: 12px; line-height: 1.8; color: var(--text-2); overflow-wrap: anywhere; }.branch-action-footer { display: flex; justify-content: flex-end; gap: 8px; padding-top: 8px; }.danger { background: var(--err); border-color: var(--err); }
.branch-feedback { border-radius: 6px; padding: 10px 12px; margin: 0 0 14px; font-size: 12px; line-height: 1.7; overflow-wrap: anywhere; }.branch-feedback.success { color: var(--ok); background: var(--ok-soft); display: flex; align-items: center; gap: 7px; }.branch-feedback.failure { color: var(--err); background: var(--err-soft); }.branch-feedback p { margin: 0; }.branch-feedback details { margin-top: 8px; }.branch-feedback pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 160px; overflow: auto; font-size: 11px; }.branch-feedback summary { cursor: pointer; }
.merge-state { padding: 13px; background: var(--warn-soft); border: 1px solid var(--border); border-radius: 7px; margin-bottom: 16px; font-size: 12px; }.merge-state strong { color: var(--text); }.merge-state p { line-height: 1.7; color: var(--text-2); margin: 6px 0 10px; }.merge-state ul { list-style: none; padding: 0; margin: 8px 0; }.merge-state li { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }.merge-state li .conflict-file { flex: 1; min-width: 100px; justify-content: flex-start; text-align: left; border: 0; background: transparent; color: var(--accent); overflow-wrap: anywhere; }
.branch-window-footer { display: flex; justify-content: space-between; align-items: center; gap: 15px; border-top: 1px solid var(--border); padding: 12px 20px; flex: none; }.branch-window-footer span { font-size: 11px; line-height: 1.6; color: var(--muted); }.branch-window-footer button { flex: none; }
@media (max-width: 600px) { .branch-window-header { padding: 13px 14px; }.branch-current { padding: 11px 14px; }.branch-tracking { width: 100%; margin: 0; }.branch-window-body { padding: 14px; }.branch-tools { flex-wrap: wrap; gap: 6px; }.branch-tools .spacer { display: none; }.branch-tools > button { flex: 1; }.branch-tabs { width: 100%; }.branch-list { max-height: 215px; }.branch-row { gap: 7px; padding: 10px; }.commit-hash { display: none; }.branch-selection-actions button { flex: 1; }.branch-window-footer { padding: 10px 14px; }.branch-window-footer span { max-width: 210px; }.branch-action-footer button { flex: 1; } }
</style>
