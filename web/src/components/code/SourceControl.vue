<script setup>
import UiIcon from '../ui/UiIcon.vue'
import GitBranches from './GitBranches.vue'
import GitConnectionRecovery from './GitConnectionRecovery.vue'
import { gitFailure, gitSnapshot } from '../../lib/gitFeedback.js'
// 源代码管理面板（M18 · P4）：分支 / 改动 / 提交 / 拉取推送。
//
// 三条产品约束：
// 1. **危险操作没有按钮**：强推、reset --hard、历史重写由后端硬拒（403），
//    界面上也不提供入口——"点了报错"比"没有按钮"更容易让人误以为能用。
// 2. 拉取默认快进；分叉由独立分支管理里的显式合并处理。
// 3. 修改工作树前同时检查编辑器草稿与磁盘状态，错误保留 Git 原文。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../../api.js'
import { useDialog } from '../../composables/useDialog.js'

const props = defineProps({
  projectId: { type: String, required: true },
  visible: { type: Boolean, default: true },
  beforeWorktreeChange: { type: Function, default: null },
})
const emit = defineEmits(['changed', 'open-file', 'open-terminal'])
const dialog = useDialog()
let disposed = false
let projectEpoch = 0
let loadRequest = 0
let pendingLoad = null
let connectionController = null
function cancelConnection() { const controller = connectionController; connectionController = null; controller?.abort() }
onBeforeUnmount(() => { disposed = true; cancelConnection() })

const status = ref(null)
const branches = ref([])
const loading = ref(false)
const busy = ref('')
const note = ref('')
const message = ref('')
const selected = ref([])     // 勾选的改动文件（空 = 全部）
const branchWindowOpen = ref(false)
const branchWindowTab = ref('local')
const errorCode = ref('')
const lastOutput = ref('')
const noteError = ref(false), dialogPending = ref(false)
const connectionRecovery = ref(false), connectionChecked = ref(false), connectionSupported = ref(false), connectionMode = ref('')

const changes = computed(() => status.value?.changes || [])
const isRepo = computed(() => !!status.value?.is_repo)
const diverged = computed(() => (status.value?.ahead > 0 && status.value?.behind > 0) || ['non_fast_forward', 'diverged', 'push_rejected', 'remote_ahead', 'branch_diverged'].includes(errorCode.value))
function operationMessage(result, fallback) {
  return [result.message || fallback, result.status_warning, result.index_warning].filter(Boolean).join('；')
}
function clearFailure() {
  noteError.value = false; errorCode.value = ''; lastOutput.value = ''
  connectionRecovery.value = false; connectionChecked.value = false; connectionSupported.value = false
}
function showFailure(error) {
  note.value = error.message || 'Git 操作未完成，请查看原始输出后重试。'
  noteError.value = true; errorCode.value = error.code || ''
  lastOutput.value = error.details || ''
  connectionRecovery.value = error.code === 'git_authentication'
  connectionChecked.value = false; connectionSupported.value = false
}
async function checkConnection(interactive = false) {
  if (busy.value || disposed || !connectionRecovery.value || (interactive && !connectionSupported.value)) return
  const pid = props.projectId, epoch = projectEpoch
  const controller = new AbortController(); connectionController = controller
  const current = () => !disposed && props.projectId === pid && projectEpoch === epoch && connectionController === controller
  connectionMode.value = interactive ? 'login' : 'check'; busy.value = `connection:${connectionMode.value}`
  try {
    const result = await api.code.gitConnection(pid, { interactive }, { signal: controller.signal })
    if (!current()) return
    connectionChecked.value = true; connectionSupported.value = result.interactive_supported === true
    noteError.value = !result.ok; errorCode.value = result.error_code || ''
    note.value = result.ok
      ? `${result.message || '远程读取权限已验证。'} 读取成功不代表推送权限，请重新执行原操作；未自动拉取或推送。`
      : gitFailure(result).message
    lastOutput.value = result.ok ? '' : (result.output || lastOutput.value)
    connectionRecovery.value = true
  } catch (error) { if (current() && !controller.signal.aborted && error.name !== 'AbortError') showFailure(error) }
  finally { if (current()) { busy.value = ''; connectionMode.value = ''; connectionController = null } }
}

function openBranches(remote = false) {
  branchWindowTab.value = remote ? 'remote' : 'local'
  branchWindowOpen.value = true
}
function onBranchChanged(result) {
  if (disposed || (result.projectId && result.projectId !== props.projectId)) return
  invalidateLoad()
  acceptStatus(result)
  clearFailure()
  note.value = operationMessage(result, result.ok ? '分支操作完成' : '合并尚未完成，请处理冲突文件。')
  noteError.value = !result.ok
  errorCode.value = result.error_code || ''
  lastOutput.value = result.ok ? '' : result.output || ''
  emit('changed', result)
}
function onBranchRefreshed(result) {
  if (disposed || result.projectId !== props.projectId) return
  invalidateLoad()
  acceptStatus(result.status)
  if (result.catalog) branches.value = result.catalog.branches || []
}
async function guardWorktree(action, pid) {
  const allowed = await props.beforeWorktreeChange?.({ action, projectId: pid })
  if (allowed === false) throw new Error('请先保存编辑器中未保存的内容，再执行 Git 操作。')
}

function invalidateLoad() {
  loadRequest++
  pendingLoad = null
  loading.value = false
}
function acceptStatus(result) {
  const snapshot = result?.is_repo !== undefined ? result : result?.status
  if (snapshot?.is_repo === undefined) return null
  status.value = snapshot
  return snapshot
}
function load({ snapshot } = {}) {
  if (disposed || props.visible === false) return Promise.resolve()
  if (pendingLoad) return pendingLoad
  const pid = props.projectId, epoch = projectEpoch, request = ++loadRequest
  const current = () => !disposed && props.projectId === pid && projectEpoch === epoch && loadRequest === request
  loading.value = true
  // Read independently: a slow branch catalogue must not delay working-tree status.
  const statusRead = (snapshot ? Promise.resolve(snapshot) : api.code.git(pid))
    .then(result => { if (current()) { acceptStatus(result); if (!result?.is_repo) branches.value = [] }; return result })
  const branchRead = (snapshot?.is_repo === false ? Promise.resolve({ branches: [] }) : api.code.gitBranches(pid))
    .then(result => { if (current() && status.value?.is_repo !== false) branches.value = result.branches || []; return result })
  pendingLoad = Promise.allSettled([statusRead, branchRead]).then(results => {
    if (!current()) return
    if (results[1].status === 'fulfilled') branches.value = status.value?.is_repo === false ? [] : results[1].value.branches || []
    for (const [index, result] of results.entries()) {
      if (result.status === 'rejected' && !(index === 1 && status.value?.is_repo === false)) showFailure(result.reason)
    }
  }).finally(() => {
    if (current()) { loading.value = false; pendingLoad = null }
  })
  return pendingLoad
}
async function refreshAfterMutation(result, refreshBranches = false) {
  // A read started before a mutation may finish afterwards; never let it replace
  // the authoritative snapshot returned by that mutation.
  invalidateLoad()
  const snapshot = acceptStatus(result)
  if (!snapshot || refreshBranches) await load({ snapshot })
}

function toggle(path) {
  selected.value = selected.value.includes(path)
    ? selected.value.filter((p) => p !== path)
    : [...selected.value, path]
}

async function commit() {
  if (busy.value || disposed) return
  const pid = props.projectId, epoch = projectEpoch
  const current = () => !disposed && props.projectId === pid && projectEpoch === epoch
  const text = message.value.trim()
  const snapshot = gitSnapshot(status.value)
  const files = selected.value.length ? [...selected.value] : null
  if (!text) {
    note.value = '提交信息不能为空'
    return
  }
  busy.value = 'commit'
  note.value = ''; clearFailure()
  try {
    await guardWorktree('commit', pid)
    if (!current()) return
    const result = await api.code.gitCommit(
      pid, text, files, snapshot
    )
    if (!current()) return
    if (!result.ok) throw gitFailure(result)
    message.value = ''
    selected.value = []
    note.value = operationMessage(result, '已提交')
    errorCode.value = ''; lastOutput.value = ''
    await refreshAfterMutation(result)
    if (current()) emit('changed', { ...result, action: 'commit', worktree_changed: false })
  } catch (e) {
    if (current()) showFailure(e)
  } finally {
    if (current()) busy.value = ''
  }
}

async function run(action, extra = {}, confirmText = '') {
  if (busy.value || disposed) return
  const pid = props.projectId, epoch = projectEpoch, branch = status.value?.branch
  const payload = { ...extra, ...gitSnapshot(status.value) }
  const current = () => !disposed && props.projectId === pid && projectEpoch === epoch
  const perform = async () => {
    if (!current() || status.value?.branch !== branch) throw new Error('当前项目或分支已变化，请关闭弹窗后重新操作。')
    if (['pull', 'stash'].includes(action)) await guardWorktree(action, pid)
    if (!current()) throw new Error('当前项目已变化，请重新操作。')
    busy.value = action
    note.value = ''; clearFailure()
    const result = await api.code.gitAction(pid, action, payload)
    if (!current()) return result
    invalidateLoad()
    acceptStatus(result)
    if (!result.ok) {
      const failure = gitFailure(result)
      if (!failure.code && /fetch first|non-fast-forward|fast-forward/i.test(result.output || '')) failure.code = 'diverged'
      showFailure(failure)
      throw failure
    }
    if (current()) {
      note.value = operationMessage(result, `${action === 'pull' ? '拉取' : action === 'push' ? '推送' : action === 'stash' ? '暂存' : '元数据更新'}完成`)
      errorCode.value = ''; lastOutput.value = ''
      emit('changed', { ...result, action, worktree_changed: ['pull', 'stash'].includes(action) })
      await refreshAfterMutation(result, action === 'fetch')
    }
    return result
  }
  busy.value = `confirm:${action}`
  try {
    if (confirmText) { dialogPending.value = true; return await dialog.open({
      title: action === 'push' ? '推送当前分支？' : action === 'pull' ? '拉取远端更新？' : '暂存当前改动？',
      description: confirmText,
      details: `分支：${branch || '未命名'}\n远端：${status.value?.remote || 'origin'}`,
      tone: 'warning', icon: 'git-branch',
      confirmText: action === 'push' ? '推送分支' : action === 'pull' ? '拉取更新' : '暂存改动',
      pendingText: '正在执行 Git 操作…', onConfirm: perform,
    }) }
    return await perform()
  } catch (e) { if (current()) showFailure(e) }
  finally { if (current()) { busy.value = ''; dialogPending.value = false } }
}

// Keep the requested choice separate so cancellation resets the visible select too.
const branchChoice = ref('')
watch(() => status.value?.branch, value => { branchChoice.value = value || '' }, { immediate: true })
const branchModel = computed({
  get: () => branchChoice.value,
  set: (value) => {
    branchChoice.value = value
    const pid = props.projectId, epoch = projectEpoch
    void checkout(value).catch(e => { if (!disposed && props.projectId === pid && projectEpoch === epoch) showFailure(e) })
      .finally(() => { if (!disposed) branchChoice.value = status.value?.branch || '' })
  },
})

async function checkout(branch) {
  if (!branch || branch === status.value?.branch || busy.value || disposed) return
  if (status.value?.dirty) { note.value = '请先提交或暂存当前改动，再切换分支。'; return }
  const pid = props.projectId, epoch = projectEpoch, previous = status.value?.branch
  const snapshot = gitSnapshot(status.value)
  const current = () => !disposed && props.projectId === pid && projectEpoch === epoch
  busy.value = `confirm:checkout:${branch}`
  dialogPending.value = true
  try {
    return await dialog.open({
      title: '切换项目分支？', description: '工作区文件将切换到目标分支；当前工作区必须保持干净。',
      details: `${previous || '当前分支'} → ${branch}`, icon: 'git-branch', tone: 'warning',
      confirmText: '切换分支', pendingText: '正在切换…',
      onConfirm: async () => {
        if (!current() || status.value?.branch !== previous) throw new Error('当前项目或分支已变化，请关闭弹窗后重新操作。')
        if (status.value?.dirty) throw new Error('工作区出现新改动，请先提交或暂存后再切换。')
        await guardWorktree('checkout', pid)
        if (!current()) throw new Error('当前项目已变化，请重新操作。')
        busy.value = `checkout:${branch}`
        clearFailure()
        const result = await api.code.gitCheckout(pid, branch, snapshot)
        if (!current()) return result
        if (!result.ok) { const failure = gitFailure(result); showFailure(failure); throw failure }
        note.value = operationMessage(result, `已切到 ${branch}`)
        errorCode.value = ''; lastOutput.value = ''
        await refreshAfterMutation(result)
        if (current()) emit('changed', { ...result, action: 'checkout', worktree_changed: true })
        return result
      },
    })
  } finally { if (current()) { busy.value = ''; dialogPending.value = false } }
}

watch(() => props.projectId, () => { projectEpoch++; cancelConnection(); invalidateLoad(); selected.value = []; status.value = null; branches.value = []; busy.value = ''; branchWindowOpen.value = false; note.value = ''; message.value = ''; dialogPending.value = false; connectionMode.value = ''; clearFailure(); load() })
watch(() => props.visible, (visible, previous) => { if (visible !== false && previous === false) void load() })
load()
defineExpose({ load })
</script>

<template>
  <div class="scm">
    <div class="head">
      <UiIcon name="git-branch" :size="15" class="panel-icon" /><span class="title">源代码管理</span>
      <span class="spacer" />
      <button class="ghost" title="刷新" aria-label="刷新面板" :disabled="!!busy || loading" @click="load"><UiIcon name="refresh" :size="14" /></button>
    </div>

    <div v-if="note && !dialogPending" class="note" :class="{ 'is-error': noteError }" :role="noteError ? 'alert' : 'status'">
      {{ note }}
      <details v-if="lastOutput"><summary>查看 Git 原始输出</summary><pre>{{ lastOutput }}</pre></details>
      <GitConnectionRecovery v-if="connectionRecovery" :disabled="!!busy" :pending="connectionMode" :checked="connectionChecked" :interactive-supported="connectionSupported" @check="checkConnection" @open-terminal="emit('open-terminal')" />
    </div>

    <div v-if="loading && !status" class="muted pad">读取中…</div>
    <div v-else-if="status && !isRepo" class="muted pad">
      当前项目不是 git 仓库：{{ status?.error || '无法读取仓库状态' }}。
      在「任务」面板里创建任务时可选自动初始化。
    </div>

    <template v-else-if="isRepo">
      <div class="branchbar">
        <UiIcon name="git-branch" :size="14" />
        <select v-model="branchModel" :disabled="!!busy" aria-label="切换分支" title="切换分支（工作区必须干净）">
          <option v-if="status?.branch && !branches.some(b => b.name === status.branch)" :value="status.branch">{{ status.branch === 'HEAD' ? '分离 HEAD' : status.branch }}</option>
          <option v-for="b in branches" :key="b.name" :value="b.name">{{ b.name }}</option>
        </select>
        <button class="ghost small branch-manager-trigger" aria-label="管理分支" :disabled="!!busy" @click="openBranches()">管理分支</button>
        <span v-if="status?.ahead || status?.behind" class="muted tiny">
          ↑{{ status?.ahead || 0 }} ↓{{ status?.behind || 0 }}
        </span>
        <span v-if="status?.dirty" class="dirty">未提交</span>
      </div>
      <div class="remote muted tiny">{{ status?.remote || '（未配置远端）' }}</div>
      <div v-if="status?.merge_in_progress" class="branch-alert" role="status"><strong>合并尚未完成</strong><p>{{ status?.conflicts?.length ? `${status.conflicts.length} 个文件存在冲突` : '冲突已处理，提交即可完成合并。' }}</p><button class="small" :disabled="!!busy" @click="openBranches()">处理合并</button></div>
      <div v-else-if="diverged" class="branch-alert" role="status"><strong>本地与远程需要同步</strong><p v-if="status?.ahead > 0 && status?.behind > 0">本地有 {{ status.ahead }} 个待推送提交，远程有 {{ status.behind }} 个待同步提交。合并远程更新后再推送。</p><p v-else>请先获取最新远程分支，再合并远程更新并推送。</p><button class="small" :disabled="!!busy" @click="openBranches(true)">管理并合并分支</button></div>

      <div class="actions">
        <button class="ghost small" :disabled="!!busy" @click="run('fetch')">拉取元数据</button>
        <button
          class="ghost small" :disabled="!!busy"
          title="只允许快进合并"
          @click="run('pull', {}, '从远端拉取（--ff-only）？有本地改动时可能失败，请先提交或暂存。')"
        >拉取</button>
        <button
          class="ghost small" :disabled="!!busy"
          @click="run('push', { branch: status?.branch }, `推送当前分支 ${status?.branch} 到 origin？`)"
        >推送</button>
        <button
          class="ghost small" :disabled="!!busy"
          title="把本地改动暂存起来"
          @click="run('stash', {}, '暂存当前改动？')"
        >暂存</button>
      </div>

      <ul class="changes">
        <li v-for="c in changes" :key="c.path" @click="toggle(c.path)">
          <input type="checkbox" :aria-label="`选择 ${c.path}`" :checked="selected.includes(c.path)" @click.stop="toggle(c.path)" />
          <span class="cstatus">{{ c.status || 'M' }}</span>
          <span class="mono ellipsis" :title="c.path">{{ c.path }}</span>
        </li>
      </ul>
      <div v-if="!changes.length" class="muted pad">工作区干净</div>

      <div class="commit">
        <textarea v-model="message" aria-label="Git 提交信息" rows="2" placeholder="提交信息（未勾选文件时提交全部改动）" />
        <div class="row">
          <span class="muted tiny">
            {{ selected.length ? `已选 ${selected.length} 个文件` : '全部改动' }}
          </span>
          <span class="spacer" />
          <button class="primary" :disabled="!!busy || (!changes.length && !status?.merge_in_progress) || !!status?.conflicts?.length" @click="commit">
            {{ busy === 'commit' ? '提交中…' : '提交' }}
          </button>
        </div>
      </div>

      <p class="muted tiny foot">分支管理支持本地与远程分支、创建、合并和安全删除。</p>
    </template>
    <GitBranches v-if="branchWindowOpen" :project-id="projectId" :open="branchWindowOpen" :visible="visible" :initial-tab="branchWindowTab" :before-worktree-change="beforeWorktreeChange" @close="branchWindowOpen = false" @changed="onBranchChanged" @refreshed="onBranchRefreshed" @open-file="emit('open-file', $event)" @open-terminal="emit('open-terminal')" />
  </div>
</template>

<style scoped>
.scm { display: flex; flex-direction: column; min-width: 0; min-height: 0; height: 100%; }
.head { display: flex; align-items: center; gap: 8px; min-height: 42px; flex: none; padding: 7px 14px; border-bottom: 1px solid var(--border); font-size: var(--fs-sm); }
.title { font-weight: var(--fw-semibold); }.panel-icon { flex: none; color: var(--muted); }
.spacer { flex: 1; }
.ghost { display: inline-flex; align-items: center; justify-content: center; min-height: 26px; border: none; background: transparent; color: var(--muted); padding: 3px 6px; }
.ghost:hover { background: var(--hover); }
.ghost.small { font-size: var(--fs-xs); }
.pad { padding: var(--sp-2-5); font-size: var(--fs-xs); }

.branchbar { min-height: 40px; display: flex; align-items: center; gap: var(--sp-2); padding: var(--sp-1-5) var(--sp-2-5); }
.branch { flex: none; font-size: var(--fs-xs); font-weight: var(--fw-semibold); }
.branchbar select { flex: 1; min-width: 0; font-size: var(--fs-xs); padding: 3px var(--sp-1-5); }
.branch-manager-trigger { flex: none; color: var(--accent); }
.branch-alert { margin: 4px 10px 12px; padding: 12px; border: 1px solid var(--border); border-radius: 7px; background: var(--warn-soft); color: var(--text); font-size: 12px; }
.branch-alert strong { font-weight: 600; }.branch-alert p { margin: 7px 0 10px; color: var(--text-2); font-size: 11px; line-height: 1.7; }.branch-alert button { min-height: 30px; font-size: 11px; }
.dirty { font-size: var(--fs-xs); padding: var(--sp-hair) 5px; border-radius: var(--r-sm); background: var(--warn-soft); color: var(--warn); }
.remote { padding: 0 var(--sp-2-5) var(--sp-1-5); font-size: var(--fs-xs); word-break: break-all; }
.actions { display: flex; flex-wrap: wrap; gap: var(--sp-1); padding: 0 var(--sp-2) var(--sp-2); border-bottom: 1px solid var(--border); }
.note { padding: var(--sp-1-5) var(--sp-2-5); font-size: var(--fs-xs); color: var(--accent); background: var(--accent-soft); }
.note.is-error { color: var(--err, #b42318); background: var(--err-soft, #fff3f2); }
.note { overflow-wrap: anywhere; }.note details { margin-top: 8px; }.note summary { cursor: pointer; }.note pre { max-height: 160px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: 11px; }

.changes { list-style: none; margin: 0; padding: var(--sp-1); overflow-y: auto; flex: 1; }
.changes li { min-height: 29px; display: flex; align-items: center; gap: var(--sp-1-5); padding: 3px var(--sp-1-5); border-radius: var(--r-sm); font-size: var(--fs-xs); cursor: pointer; }
.changes li:hover { background: var(--bg); }
.cstatus { font-size: var(--fs-xs); color: var(--warn); width: 16px; flex: none; }
.ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.commit { background: var(--panel-soft); border-top: 1px solid var(--border); padding: var(--sp-2) var(--sp-2-5); }
.commit textarea { width: 100%; font-size: var(--fs-sm); }
.commit .row { display: flex; align-items: center; margin-top: var(--sp-1-5); }
.tiny { font-size: var(--fs-xs); }
.foot { padding: 0 var(--sp-2-5) var(--sp-2); margin: 0; }
</style>
