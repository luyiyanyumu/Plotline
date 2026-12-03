<script setup>
import { computed, provide, ref, shallowRef, watch } from 'vue'
import { api } from '../../api.js'
import { changeSourceLabel, finalSourceEdits, locateSourceNode, maxSourceEdits, moveNeighbor, previewSourceEdits, sourceEditorKey } from '../../lib/designSourceEdits.js'
import UiIcon from '../ui/UiIcon.vue'
import DesignSourceNode from './DesignSourceNode.vue'
import NativeOdooCanvas from './NativeOdooCanvas.vue'

const props = defineProps({
  views: { type: Array, required: true },
  selectedId: { type: String, default: '' },
  nodes: { type: Array, default: () => [] },
  native: { type: Object, default: null },
  loading: Boolean,
  error: { type: String, default: '' },
  revision: { type: String, default: '' },
  projectId: { type: String, default: '' },
  readonly: Boolean,
  dirtySource: Boolean,
  visible: { type: Boolean, default: true },
  showSelector: { type: Boolean, default: true },
  mode: { type: String, default: 'edit' },
  designChannel: { type: String, default: '' },
  scopeClass: { type: String, default: '' },
  toolbarTarget: { default: null },
})
const emit = defineEmits(['select', 'retry', 'saved', 'dirty-change', 'saving-change', 'design-frame'])

const selected = computed(() => props.views.find(view => view.id === props.selectedId))
const draftKey = computed(() => props.projectId && props.selectedId
  ? 'code-agent-source-layout-draft:' + JSON.stringify([props.projectId, props.selectedId]) : '')
const baseNodes = shallowRef([])
const revision = ref('')
const edits = shallowRef([])
const future = shallowRef([])
const selectedNodeId = ref('')
const savingKey = ref('')
const conflict = ref(false)
const message = ref('')
const storageError = ref(false)
const saving = computed(() => !!savingKey.value && savingKey.value === draftKey.value)
const editable = computed(() => !!props.projectId && !!revision.value && !props.loading && !props.error && !props.native?.unavailableReason && !props.readonly)
const interactive = computed(() => editable.value && props.mode === 'edit' && !saving.value && !conflict.value && props.visible)
const rendered = computed(() => previewSourceEdits(baseNodes.value, edits.value))
const picked = computed(() => locateSourceNode(rendered.value, selectedNodeId.value))
const changes = computed(() => finalSourceEdits(edits.value))
const dirty = computed(() => !!changes.value.length)
const canUndo = computed(() => interactive.value && !!edits.value.length)
const canRedo = computed(() => interactive.value && !!future.value.length)
const invalidLabel = computed(() => changes.value.some(edit => typeof edit.label === 'string' &&
  (!edit.label.trim() || [...edit.label.trim()].length > 180 || /[\u0000-\u001f\u007f]/.test(edit.label))))
const canSave = computed(() => interactive.value && dirty.value && !props.dirtySource && !invalidLabel.value)

function readDraft(key) {
  if (!key) return null
  try {
    const stored = JSON.parse(localStorage.getItem(key))
    return stored && typeof stored.revision === 'string' && Array.isArray(stored.nodes)
      && Array.isArray(stored.edits) && stored.edits.length > 0 && stored.edits.length <= maxSourceEdits
      && stored.edits.every(edit => edit && typeof edit.node_id === 'string' &&
        (typeof edit.label === 'string' || ['up', 'down'].includes(edit.move))) ? stored : null
  } catch { return null }
}

function clearDraft(key) {
  if (key) localStorage.removeItem(key)
}

function setEdits(next, keepFuture = false) {
  if (next.length > maxSourceEdits) { message.value = '本次修改已达上限，请先保存。'; return }
  if (!keepFuture) future.value = []
  edits.value = next
  message.value = ''
  try {
    if (dirty.value) {
      localStorage.setItem(draftKey.value, JSON.stringify({revision: revision.value, nodes: baseNodes.value, edits: next}))
    } else clearDraft(draftKey.value)
    storageError.value = false
  } catch { storageError.value = true }
}

watch([draftKey, () => props.revision, () => props.nodes], ([key, version, nodes], previous) => {
  const changedView = key !== previous?.[0]
  if (changedView) {
    selectedNodeId.value = ''
    future.value = []
    message.value = ''
    storageError.value = false
    conflict.value = false
    const stored = readDraft(key)
    edits.value = stored?.edits || []
    if (stored) {
      baseNodes.value = stored.nodes
      revision.value = stored.revision
    }
  }
  if (edits.value.length) {
    if (version && version !== revision.value) conflict.value = true
    if (version && version === revision.value && nodes?.length) baseNodes.value = nodes
    return
  }
  if (version !== revision.value) future.value = []
  baseNodes.value = nodes
  revision.value = version
}, {immediate: true})
watch(dirty, value => emit('dirty-change', value), {immediate: true, flush: 'sync'})
watch(saving, value => emit('saving-change', value), {flush: 'sync'})
watch(() => props.mode, mode => { if (mode !== 'edit') selectedNodeId.value = '' })

function pick(id) {
  if (!interactive.value) return
  selectedNodeId.value = locateSourceNode(rendered.value, id) ? id : ''
}
provide(sourceEditorKey, { interactive, selectedNodeId, pick })

function rename(value) {
  if (!interactive.value || !picked.value) return
  setEdits(changeSourceLabel(baseNodes.value, edits.value, selectedNodeId.value, value))
}
function move(direction) {
  if (!interactive.value || !moveNeighbor(picked.value, direction)) return
  setEdits([...edits.value, {node_id: selectedNodeId.value, move: direction}])
}
function undo() {
  if (!canUndo.value) return
  future.value = [...future.value, edits.value.at(-1)]
  setEdits(edits.value.slice(0, -1), true)
}
function redo() {
  if (!canRedo.value) return
  const step = future.value.at(-1)
  future.value = future.value.slice(0, -1)
  setEdits([...edits.value, step], true)
}
function discard() {
  if (saving.value) return
  const reload = conflict.value
  setEdits([])
  conflict.value = false
  selectedNodeId.value = ''
  if (reload) emit('retry')
}
async function save() {
  if (!canSave.value || !selected.value) return
  const key = draftKey.value, project = props.projectId, view = selected.value
  const payload = {path: view.path, view_id: view.id, revision: revision.value,
    edits: changes.value.map(edit => typeof edit.label === 'string' ? {...edit, label: edit.label.trim()} : edit)}
  let submittedDraft
  try { submittedDraft = localStorage.getItem(key) } catch { /* The in-memory draft still saves. */ }
  savingKey.value = key
  message.value = ''
  try {
    const result = await api.code.saveDesignSourceLayout(project, payload)
    if (draftKey.value !== key) {
      try { if (submittedDraft && localStorage.getItem(key) === submittedDraft) clearDraft(key) } catch { /* Keep the other view active. */ }
      return
    }
    baseNodes.value = result.nodes
    revision.value = result.revision
    selectedNodeId.value = ''
    setEdits([])
    message.value = '已保存到视图文件。'
    emit('saved', {...result, path: view.path, view_id: view.id})
  } catch (error) {
    if (draftKey.value !== key) return
    if (error.status === 409) conflict.value = true
    else message.value = error.message || '保存失败，请重试。'
  } finally { if (savingKey.value === key) savingKey.value = '' }
}
const modules = computed(() => {
  const groups = new Map()
  for (const view of props.views) {
    if (!groups.has(view.module)) groups.set(view.module, [])
    groups.get(view.module).push(view)
  }
  return groups
})
const layout = computed(() => {
  if (selected.value?.kind !== 'list') return { type: 'group', children: rendered.value }
  if (rendered.value.length === 1 && rendered.value[0].type === 'list') return rendered.value[0]
  return { type: 'list', children: rendered.value }
})
const canvas = ref(null)
function scrollContent(payload) {
  canvas.value?.scrollContent(payload)
}
defineExpose({undo, redo, save, canSave, canUndo, canRedo, scrollContent})
</script>

<template>
  <section class="source-layout" :class="{ 'has-native': native }" aria-label="源码布局">
    <Teleport :to="toolbarTarget || 'body'" :disabled="!toolbarTarget">
    <div v-if="mode === 'edit' || showSelector || conflict || message" class="source-toolbar" :class="{ docked: toolbarTarget }">
      <strong><UiIcon name="layers" :size="16" />{{ native ? '原生视图 · 本地模拟数据' : '源码结构' }}</strong>
      <label v-if="showSelector">
        <span>业务视图</span>
        <select aria-label="选择业务视图" :value="selectedId" :disabled="saving || dirty" @change="$emit('select', $event.target.value)">
          <optgroup v-for="[moduleName, options] in modules" :key="moduleName" :label="moduleName">
            <option v-for="view in options" :key="view.id" :value="view.id">
              {{ view.title }} · {{ view.kind === 'form' ? '表单' : '列表' }}
            </option>
          </optgroup>
        </select>
      </label>
      <div v-if="mode === 'edit' && (editable || dirty)" class="source-save-controls">
        <button type="button" :disabled="!canUndo" @click="undo">撤销修改</button>
        <button type="button" :disabled="!canRedo" @click="redo">重做修改</button>
        <button v-if="dirty && !conflict" type="button" :disabled="saving" @click="discard">放弃修改</button>
        <button type="button" class="primary" :disabled="!canSave" @click="save">{{ saving ? '正在保存…' : '保存布局' }}</button>
      </div>
      <div v-if="mode === 'edit' && editable" class="source-inspector" aria-label="所选元素属性">
        <label>显示名称<input aria-label="显示名称" type="text" :value="picked?.node.label || ''" placeholder="选择字段、按钮或页签" :disabled="!picked || !interactive" maxlength="180" @input="rename($event.target.value)" /></label>
        <button type="button" :disabled="!picked || !interactive || !moveNeighbor(picked, 'up')" @click="move('up')">上移</button>
        <button type="button" :disabled="!picked || !interactive || !moveNeighbor(picked, 'down')" @click="move('down')">下移</button>
      </div>
      <div v-if="conflict" class="source-feedback" role="alert">
        <span>视图文件已在其他位置修改，当前草稿已保留。</span>
        <button type="button" :disabled="saving" @click="discard">放弃修改并重新读取</button>
      </div>
      <p v-else-if="dirtySource" class="source-feedback" role="status">此视图文件在代码编辑器中有未保存修改，请先保存编辑器草稿。</p>
      <p v-else-if="invalidLabel" class="source-feedback" role="status">请输入 1 至 180 个字符的显示名称。</p>
      <p v-else-if="storageError" class="source-feedback" role="status">浏览器未能暂存草稿，请在离开前保存布局。</p>
      <p v-else-if="message" class="source-feedback" role="status">{{ message }}</p>
    </div>
    </Teleport>
    <article v-if="selected" :key="selected.id" class="source-sheet" :aria-label="selected.title" :aria-busy="loading">
      <header v-if="!native" class="source-heading">
        <h2>{{ selected.title }}</h2>
        <p>{{ editable ? '结构预览。点选字段、按钮或页签可修改名称和排列顺序。' : '只读结构预览' }}</p>
      </header>
      <div v-if="loading" class="source-message" role="status">正在读取视图定义…</div>
      <div v-else-if="error" class="source-message" role="alert">
        <span>{{ error }}</span>
        <button type="button" @click="$emit('retry')">重试</button>
      </div>
      <div v-else-if="native?.unavailableReason" class="source-message" role="alert">{{ native.unavailableReason }}</div>
      <NativeOdooCanvas ref="canvas" v-else-if="native" :key="selected.id" :native="native" :nodes="baseNodes" :edits="conflict ? [] : edits" :picked="selectedNodeId" :interactive="interactive" :design-channel="designChannel" :scope-class="scopeClass" :mode="mode" @pick="pick" @design-frame="emit('design-frame', $event)" />
      <DesignSourceNode v-else-if="rendered.length" :node="layout" />
      <div v-else class="source-message" role="status">此视图没有可展示的布局元素。</div>
      <footer class="source-path"><UiIcon name="file-code" :size="14" /><code>{{ selected.path }}</code></footer>
    </article>
  </section>
</template>

<style scoped>
.source-layout { flex: 1; min-width: 0; min-height: 0; overflow: auto; overscroll-behavior: contain; padding: clamp(12px, 2.5%, 28px); color: var(--text); background: var(--bg); }
.source-toolbar, .source-sheet { max-width: 1100px; margin-inline: auto; }
.source-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 18px; margin-bottom: 12px; }
.source-toolbar strong, .source-toolbar label { display: flex; align-items: center; gap: 7px; }
.source-toolbar strong { font-size: var(--fs-sm); }
.source-toolbar strong > svg { color: var(--accent); }
.source-toolbar label { min-width: 0; color: var(--muted); font-size: var(--fs-xs); }
.source-toolbar label span { white-space: nowrap; }
.source-toolbar select { min-width: 0; width: auto; max-width: min(28rem, 100%); font: inherit; color: var(--text); text-overflow: ellipsis; }
.source-toolbar { position: sticky; top: 0; z-index: 1; padding: 8px 0; background: var(--bg); }
.source-save-controls, .source-inspector, .source-feedback { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.source-save-controls { margin-left: auto; }
.source-inspector, .source-feedback { flex-basis: 100%; padding-top: 6px; border-top: 1px solid var(--border); }
.source-inspector input { width: clamp(105px, 20vw, 260px); min-width: 0; }
.source-feedback { margin: 0; color: var(--muted); font-size: var(--fs-xs); }
.source-sheet { padding: clamp(14px, 3%, 30px); border: 1px solid var(--border); border-radius: var(--radius); background: var(--panel); }
.source-heading { margin-bottom: 20px; }
.source-heading h2 { margin: 0; font-size: var(--fs-xl); font-weight: var(--fw-semibold); line-height: var(--lh-tight); overflow-wrap: anywhere; }
.source-heading p { margin: 5px 0 0; color: var(--muted); font-size: var(--fs-xs); }
.source-path { display: flex; align-items: baseline; gap: 7px; margin-top: 24px; padding-top: 12px; border-top: 1px solid var(--border); color: var(--muted); }
.source-path code { overflow-wrap: anywhere; font-size: var(--fs-2xs); }
.source-message { display: flex; align-items: center; gap: 10px; min-height: 56px; color: var(--muted); font-size: var(--fs-sm); }
.source-layout.has-native { display: flex; flex-direction: column; padding: 0 8px; }
.source-layout.has-native:has(.native-host) { height: 100%; box-sizing: border-box; padding: 0; }
.source-toolbar.docked { position: static; box-sizing: border-box; width: 100%; max-width: none; padding: 6px 14px; margin: 0; }
.has-native .source-sheet, .has-native .source-toolbar { max-width: none; width: 100%; margin: 0; }
.has-native .source-sheet { display: flex; flex-direction: column; flex: 1; min-height: 300px; padding: 0; overflow: hidden; }
.has-native .source-path { flex: none; padding: 6px 10px; margin: 0; }
</style>
