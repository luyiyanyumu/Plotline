<script setup>
import { computed, inject, ref, useId } from 'vue'
import { sourceEditorKey } from '../../lib/designSourceEdits.js'
import UiIcon from '../ui/UiIcon.vue'

const props = defineProps({ node: { type: Object, required: true } })
const instance = useId()
const editor = inject(sourceEditorKey, null)
const tabKey = ref(null)
const children = computed(() => props.node.children || [])
const tabs = computed(() => children.value.filter(child => child.type === 'tab'))
const columns = computed(() => children.value.filter(child => child.type === 'field' || child.type === 'action'))
const activeTab = computed(() => Math.max(0, tabs.value.findIndex((tab, index) => (tab.nodeId || index) === tabKey.value)))
const canSelect = node => !!(node?.nodeId && editor?.interactive.value)
function editTarget(node) {
  if (!canSelect(node)) return {}
  return {
    'data-node-id': node.nodeId,
    class: { 'source-selectable': true, 'source-picked': editor.selectedNodeId.value === node.nodeId },
    onClick: () => editor.pick(node.nodeId),
  }
}
function chooseTab(index) {
  const tab = tabs.value[index]
  tabKey.value = tab.nodeId || index
  if (canSelect(tab)) editor.pick(tab.nodeId)
}

function moveTab(event, index) {
  const count = tabs.value.length
  let next
  switch (event.key) {
    case 'ArrowLeft': next = (index + count - 1) % count; break
    case 'ArrowRight': next = (index + 1) % count; break
    case 'Home': next = 0; break
    case 'End': next = count - 1; break
    default: return
  }
  event.preventDefault()
  event.stopPropagation()
  chooseTab(next)
  event.currentTarget.parentElement.children[next].focus()
}
</script>

<template>
  <section v-if="node.type === 'group' || node.type === 'tab'" class="source-group">
    <button v-if="node.type === 'group' && !node.label && canSelect(node)" class="source-group-handle"
      type="button" aria-label="编辑无标题分组" title="编辑无标题分组" v-bind="editTarget(node)"><UiIcon name="layers" :size="13" /></button>
    <h3 v-if="node.type === 'group' && node.label">
      <button v-if="canSelect(node)" class="source-label-button" type="button" v-bind="editTarget(node)">{{ node.label }}</button>
      <template v-else>{{ node.label }}</template>
    </h3>
    <div class="source-blocks">
      <DesignSourceNode v-for="(child, index) in children" :key="child.nodeId || index" :node="child" />
    </div>
  </section>
  <div v-else-if="node.type === 'field'" class="source-field" v-bind="editTarget(node)"
    :role="canSelect(node) ? 'button' : undefined" :tabindex="canSelect(node) ? 0 : undefined"
    :aria-pressed="canSelect(node) ? editor.selectedNodeId.value === node.nodeId : undefined"
    @keydown.enter="canSelect(node) && editor.pick(node.nodeId)" @keydown.space.prevent="canSelect(node) && editor.pick(node.nodeId)">
    <span>{{ node.label }}</span><span class="source-blank" aria-hidden="true"></span>
  </div>
  <button v-else-if="node.type === 'action'" type="button" class="source-action" :disabled="!canSelect(node)" v-bind="editTarget(node)">{{ node.label }}</button>
  <h3 v-else-if="node.type === 'heading'" class="source-subheading">
    <button v-if="canSelect(node)" class="source-label-button" type="button" v-bind="editTarget(node)">{{ node.label }}</button>
    <template v-else>{{ node.label }}</template>
  </h3>
  <div v-else-if="node.type === 'tabs' && tabs.length" class="source-notebook">
    <div class="source-tabs" role="tablist" :aria-label="node.label || '表单页签'">
      <button v-for="(tab, index) in tabs" :id="`${instance}-tab-${index}`" :key="tab.nodeId || index" type="button" v-bind="editTarget(tab)"
        role="tab" :aria-selected="index === activeTab" :aria-controls="`${instance}-panel-${index}`"
        :tabindex="index === activeTab ? 0 : -1" @click="chooseTab(index)" @keydown="moveTab($event, index)">
        {{ tab.label || `页签 ${index + 1}` }}
      </button>
    </div>
    <div v-for="(tab, index) in tabs" :id="`${instance}-panel-${index}`" :key="index" class="source-tabpanel"
      role="tabpanel" :aria-labelledby="`${instance}-tab-${index}`" :hidden="index !== activeTab" tabindex="0">
      <DesignSourceNode v-if="index === activeTab" :node="tab" />
    </div>
  </div>
  <div v-else-if="node.type === 'list'" class="source-list">
    <h3 v-if="node.label">
      <button v-if="canSelect(node)" class="source-label-button" type="button" v-bind="editTarget(node)">{{ node.label }}</button>
      <template v-else>{{ node.label }}</template>
    </h3>
    <div class="source-list-scroll" role="region" :aria-label="node.label || '列表布局'" tabindex="0">
      <table :aria-label="node.label || '业务列表'">
        <thead v-if="columns.length"><tr><th v-for="(column, index) in columns" :key="column.nodeId || index" scope="col"><button v-if="canSelect(column)" class="source-label-button" type="button" v-bind="editTarget(column)">{{ column.label }}</button><template v-else>{{ column.label }}</template></th></tr></thead>
        <tbody><tr><td :colspan="Math.max(1, columns.length)">仅展示列表结构</td></tr></tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.source-group, .source-notebook, .source-list { min-width: 0; width: 100%; }
h3 { margin: 0 0 10px; font-size: var(--fs-sm); font-weight: var(--fw-semibold); overflow-wrap: anywhere; }
.source-blocks { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 10px 18px; }
.source-blocks > .source-group { flex: 1 1 250px; }
.source-field { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); align-items: center; gap: 10px; width: 100%; color: var(--text-2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
.source-blank { min-height: 25px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--panel-soft); }
.source-action:disabled { opacity: 1; min-height: 28px; padding: 4px 10px; color: var(--muted); background: var(--panel-soft); cursor: default; font-size: var(--fs-xs); }
.source-subheading { width: 100%; margin: 4px 0 0; }
.source-tabs { display: flex; align-items: stretch; gap: 5px; max-width: 100%; overflow-x: auto; border-bottom: 1px solid var(--border); }
.source-tabs button { flex-shrink: 0; padding: 6px 10px; border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: var(--muted); font-size: var(--fs-sm); }
.source-tabs button[aria-selected="true"] { border-bottom-color: var(--accent); color: var(--accent); }
.source-tabs button:focus-visible { outline-offset: -3px; }
.source-tabpanel { padding: 14px 0 2px; }
.source-list-scroll { overflow-x: auto; border: 1px solid var(--border); border-radius: var(--radius-sm); }
.source-list table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); }
.source-list th { padding: 9px 12px; background: var(--panel-soft); color: var(--text-2); border-bottom: 1px solid var(--border); font-weight: var(--fw-medium); text-align: start; white-space: nowrap; }
.source-list td { padding: 18px 12px; color: var(--muted); text-align: start; }
.source-label-button { min-height: 24px; border: 0; padding: 1px 4px; background: transparent; color: inherit; font: inherit; text-align: start; }
.source-group { position: relative; }
.source-group-handle { position: absolute; z-index: 1; inset-inline-end: 0; top: -10px; padding: 1px 3px; min-height: 18px; opacity: 0; pointer-events: none; background: var(--panel); color: var(--muted); }
.source-group:hover > .source-group-handle, .source-group-handle:focus-visible, .source-group-handle.source-picked { opacity: 1; pointer-events: auto; }
.source-group:has(.source-group:hover) > .source-group-handle:not(:focus-visible):not(.source-picked) { opacity: 0; pointer-events: none; }
.source-selectable { cursor: pointer; border-radius: var(--radius-sm); }
.source-selectable:hover, .source-selectable:focus-visible { outline: 1px solid var(--accent); outline-offset: 1px; }
.source-selectable.source-picked { outline: 2px solid var(--accent); outline-offset: 1px; background-color: var(--accent-soft, var(--panel-soft)); }
</style>
