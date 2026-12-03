<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import UiIcon from '../ui/UiIcon.vue'
import { api } from '../../api.js'
import { entryPath } from '../../lib/structureWorkbench.js'

const props = defineProps({
  projectId: { type: String, required: true },
  tree: { type: String, required: true },
  node: { type: Object, default: null },
  writable: Boolean,
  active: Boolean,
  sessionId: { type: String, default: '' },
})
const emit = defineEmits(['created', 'open-file', 'select-root'])
const isDirectory = computed(() => !props.node || props.node.kind === 'dir')
const canWrite = computed(() => props.tree === 'main' && props.writable)
const draft = ref(null)
const nameInput = ref(null)
const saving = ref(false)
const error = ref('')
const generating = ref(false)
const draftStatus = ref('')
let controller
let trigger

async function start(kind, event) {
  if (!canWrite.value || !isDirectory.value || saving.value) return
  trigger = event.currentTarget
  error.value = ''
  draftStatus.value = ''
  draft.value = { kind, parent: props.node?.path || '', name: '', content: '', instruction: '' }
  await nextTick()
  nameInput.value?.focus()
}
async function cancel() {
  if (saving.value) return
  draft.value = null
  await nextTick()
  trigger?.focus()
}
function stopGeneration() {
  controller?.abort()
  controller = null
  generating.value = false
  draftStatus.value = ''
}
watch([
  () => draft.value?.name, () => draft.value?.instruction, () => draft.value?.content,
  () => props.active, () => props.projectId, () => props.tree, () => props.sessionId, canWrite,
], stopGeneration, { flush: 'sync' })
onBeforeUnmount(stopGeneration)

async function generate() {
  const target = draft.value
  if (!target || target.kind !== 'file' || !canWrite.value || !props.active || saving.value || generating.value) return
  if (!target.instruction.trim() || !target.name.trim()) return
  const request = new AbortController()
  controller = request
  generating.value = true
  error.value = ''
  draftStatus.value = ''
  try {
    const path = entryPath(target.parent, target.name)
    const response = await api.code.draftStructureFile(props.projectId, {
      path, tree: props.tree, instruction: target.instruction, content: target.content,
      ...(props.sessionId ? { session_id: props.sessionId } : {}),
    }, { signal: request.signal })
    if (request.signal.aborted || draft.value !== target) return
    if (typeof response?.content !== 'string') throw new Error('模型未返回文件正文，请重试。')
    controller = null
    generating.value = false
    target.content = response.content
    draftStatus.value = '正文已生成，可继续编辑。'
  } catch (cause) {
    if (!request.signal.aborted) error.value = cause.message || '生成正文失败，请重试。'
  } finally {
    if (controller === request) {
      controller = null
      generating.value = false
    }
  }
}
async function create() {
  if (!draft.value || !canWrite.value || saving.value || generating.value) return
  const { kind, parent, name, content } = draft.value
  const { projectId, tree } = props
  saving.value = true
  error.value = ''
  try {
    const path = entryPath(parent, name)
    const entry = await api.code.createStructureEntry(projectId, {
      path, kind, tree, ...(kind === 'file' ? { content } : {}),
    })
    draft.value = null
    emit('created', { ...entry, projectId, tree })
  } catch (cause) {
    error.value = cause.message || '创建失败，请重试。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="structure-tools" aria-label="项目结构编辑">
    <div class="selection">
      <button class="root" type="button" title="选择项目根目录" @click="emit('select-root')">
        <UiIcon name="folder-open" :size="15" /><span>项目根目录</span>
      </button>
      <template v-if="node?.path">
        <UiIcon name="chevron-right" :size="12" />
        <span class="relative-path" :title="node.path">{{ node.path }}</span>
      </template>
    </div>
    <div class="entry-actions">
      <template v-if="isDirectory && canWrite">
        <button type="button" class="create-file" :disabled="!!draft" @click="start('file', $event)"><UiIcon name="plus" :size="14" />新建文件</button>
        <button type="button" :disabled="!!draft" @click="start('dir', $event)"><UiIcon name="folder" :size="14" />新建目录</button>
      </template>
      <button v-if="node?.kind === 'file'" type="button" class="create-file"
        @click="emit('open-file', { path: node.path, tree, line: 1 })">
        <UiIcon :name="canWrite ? 'edit' : 'file'" :size="14" />{{ canWrite ? '编辑文件' : '打开文件' }}
      </button>
      <span v-if="!canWrite" class="permission">{{ tree === 'main' ? '只读' : '任务工作树 · 只读' }}</span>
    </div>
    <form v-if="draft" class="entry-form" aria-label="创建项目条目" @submit.prevent="create" @keydown.esc.stop.prevent="cancel">
      <header><strong>{{ draft.kind === 'dir' ? '新建目录' : '新建文件' }}</strong><span class="target" :title="draft.parent">{{ draft.parent || '项目根目录' }}/</span></header>
      <label>{{ draft.kind === 'dir' ? '目录名称' : '文件名称' }}
        <input ref="nameInput" v-model="draft.name" :aria-label="draft.kind === 'dir' ? '目录名称' : '文件名称'" autocomplete="off"
          spellcheck="false" required :disabled="saving" />
      </label>
      <template v-if="draft.kind === 'file'">
        <label>节点说明 <small>可选</small>
          <textarea v-model="draft.instruction" aria-label="节点说明" placeholder="描述这个文件的用途和需要实现的功能" rows="2" :disabled="saving" />
        </label>
        <div class="body-label">
          <label>初始内容 <small>可选</small></label>
          <button type="button" :disabled="saving || generating || !canWrite || !draft.name.trim() || !draft.instruction.trim()" @click="generate">
            <UiIcon name="sparkles" :size="13" />{{ generating ? '生成中…' : draft.content ? 'AI 改写正文' : 'AI 生成正文' }}
          </button>
        </div>
        <textarea v-model="draft.content" class="file-body" aria-label="初始内容" spellcheck="false" rows="4" :disabled="saving" />
        <span v-if="draftStatus" class="draft-status" role="status">{{ draftStatus }}</span>
      </template>
      <p v-if="error" role="alert">{{ error }}</p>
      <footer>
        <button type="button" :disabled="saving" @click="cancel">取消</button>
        <button class="primary" type="submit" :disabled="saving || generating || !canWrite || !draft.name.trim()">{{ saving ? '创建中…' : draft.kind === 'dir' ? '创建目录' : '创建文件' }}</button>
      </footer>
    </form>
  </section>
</template>

<style scoped>
.structure-tools { position: relative; flex: none; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 12px; padding: 6px 12px; border-bottom: 1px solid var(--border); background: var(--panel); font-size: var(--fs-xs); }
.selection, .entry-actions, header, footer { display: flex; align-items: center; gap: 6px; min-width: 0; }
.selection { flex: 1 1 130px; color: var(--muted); }
.selection > svg, button { flex: none; }
.relative-path, .target { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: var(--font-mono, monospace); }
button { display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 28px; padding: 3px 8px; font-size: inherit; }
button.root { padding-inline: 3px; background: transparent; border-color: transparent; color: var(--muted); }
button.root:hover { color: var(--text); background: var(--hover); }
.create-file { color: var(--accent); }
.permission, .target, small { color: var(--muted); }
.entry-form { position: absolute; z-index: 24; inset-inline-end: 10px; top: calc(100% + 4px); width: min(365px, calc(100% - 20px)); max-height: min(60vh, 490px); overflow: auto; display: grid; gap: 10px; padding: 14px; background: var(--panel); border: 1px solid var(--border); border-radius: var(--r-md); box-shadow: var(--shadow-pop); }
.entry-form header { justify-content: space-between; gap: 12px; }
.entry-form strong { white-space: nowrap; font-size: var(--fs-sm); }
.entry-form label { display: block; }
.entry-form input, .entry-form textarea { display: block; width: 100%; margin-top: 4px; font: inherit; }
.entry-form textarea { resize: vertical; max-height: 160px; }
.body-label { display: flex; justify-content: space-between; align-items: center; }
.entry-form .file-body { margin-top: -6px; font-family: var(--font-mono, monospace); }
.draft-status { color: var(--muted); }
.entry-form footer { justify-content: flex-end; }
.entry-form p { margin: 0; color: var(--err); overflow-wrap: anywhere; }
</style>
