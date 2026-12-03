<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import UiIcon from '../ui/UiIcon.vue'
import { sessionPhaseLabel } from '../../lib/sessionPresentation.js'

const props = defineProps({
  conversations: { type: Array, default: () => [] },
  selectedId: { type: String, default: '' },
  creating: Boolean,
  deleting: { type: String, default: '' },
  loading: Boolean,
  disabled: Boolean,
  error: { type: String, default: '' },
})
const emit = defineEmits(['select', 'create', 'delete', 'refresh'])
const listId = useId()
const root = ref(null)
const trigger = ref(null)
const list = ref(null)
const open = ref(false)
const listPosition = ref({})
const selected = computed(() => props.conversations.find(item => item.id === props.selectedId))
const triggerDisabled = computed(() => props.disabled || !props.conversations.length)
const selectedTitle = computed(() => selected.value
  ? titleOf(selected.value)
  : props.conversations.length ? '选择对话' : props.loading ? '加载对话中…' : '暂无对话')

function titleOf(item) {
  return item.title || '项目对话'
}

function describe(item) {
  return titleOf(item) + (item.busy ? ` · ${sessionPhaseLabel(item.phase)}` : '')
}

function placeList() {
  if (!open.value || !trigger.value) return
  const anchor = trigger.value.getBoundingClientRect()
  if (!anchor.width || !anchor.height) {
    closeList()
    return
  }
  const edge = 8
  const gap = 4
  const width = Math.min(Math.max(anchor.width, 248), window.innerWidth - 2 * edge)
  const left = Math.max(edge, Math.min(anchor.left, window.innerWidth - width - edge))
  const below = window.innerHeight - anchor.bottom - gap - edge
  const above = anchor.top - gap - edge
  const placeAbove = below < 200 && above > below
  listPosition.value = {
    left: `${left}px`,
    width: `${width}px`,
    maxHeight: `${Math.min(320, Math.max(0, placeAbove ? above : below))}px`,
    ...(placeAbove ? { bottom: `${window.innerHeight - anchor.top + gap}px` } : { top: `${anchor.bottom + gap}px` }),
  }
}

function closeList(restoreFocus = false) {
  if (!open.value) return
  open.value = false
  if (restoreFocus) trigger.value?.focus({ preventScroll: true })
}

function choices() {
  return Array.from(list.value?.querySelectorAll('.select-conversation:not(:disabled)') || [])
}

async function openList() {
  if (triggerDisabled.value || open.value) return
  open.value = true
  placeList()
  await nextTick()
  const buttons = choices()
  const selectedIndex = props.conversations.findIndex(item => item.id === props.selectedId)
  buttons[Math.max(0, selectedIndex)]?.focus()
}

function toggleList() {
  if (open.value) closeList(true)
  else openList()
}

function navigateChoices(event) {
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  const buttons = choices()
  if (!buttons.length) return
  event.preventDefault()
  event.stopPropagation()
  const current = buttons.indexOf(document.activeElement)
  let next
  if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = buttons.length - 1
  else if (event.key === 'ArrowDown') next = (current + 1) % buttons.length
  else next = current <= 0 ? buttons.length - 1 : current - 1
  buttons[next].focus()
}

function onEscape(event) {
  if (!open.value) return
  event.preventDefault()
  event.stopPropagation()
  closeList(true)
}

function onFocusOut(event) {
  const destination = event.relatedTarget
  if (destination !== trigger.value && !list.value?.contains(destination)) closeList()
}

function onOutsidePointer(event) {
  if (!event.composedPath().includes(root.value)) closeList()
}

function onScroll(event) {
  if (!event.composedPath().includes(list.value)) placeList()
}

function selectConversation(id) {
  closeList(true)
  emit('select', id)
}

function deleteConversation(id) {
  closeList(true)
  emit('delete', id)
}

function createConversation() {
  closeList()
  emit('create')
}

watch(triggerDisabled, disabled => { if (disabled) closeList() })
onMounted(() => {
  document.addEventListener('pointerdown', onOutsidePointer, true)
  window.addEventListener('resize', placeList)
  window.addEventListener('scroll', onScroll, true)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onOutsidePointer, true)
  window.removeEventListener('resize', placeList)
  window.removeEventListener('scroll', onScroll, true)
})
</script>

<template>
  <div ref="root" class="conversation-navigation" @focusout="onFocusOut" @keydown.esc="onEscape">
    <button
      ref="trigger"
      type="button"
      class="conversation-trigger"
      :aria-expanded="open"
      :aria-controls="open ? listId : undefined"
      :aria-label="selected ? `切换对话：${describe(selected)}` : selectedTitle"
      :title="selected ? describe(selected) : selectedTitle"
      :disabled="triggerDisabled"
      @click="toggleList"
      @keydown.down.stop.prevent="openList"
      @keydown.up.stop.prevent="openList"
    >
      <span v-if="selected?.busy" class="running-dot" aria-hidden="true" />
      <span class="current-title">{{ selectedTitle }}</span>
      <UiIcon name="chevron-down" :size="13" />
    </button>

    <ul v-if="open" :id="listId" ref="list" class="conversation-list" :style="listPosition" aria-label="项目对话列表" @keydown="navigateChoices">
      <li v-for="item in conversations" :key="item.id" class="conversation-option" :class="{ selected: selectedId === item.id }">
        <button type="button" class="select-conversation" :aria-current="selectedId === item.id ? 'true' : undefined" :title="describe(item)" :disabled="disabled" @click="selectConversation(item.id)">
          <span class="option-copy">
            <span class="option-title">{{ titleOf(item) }}</span>
            <span v-if="item.busy" class="conversation-phase"><span class="running-dot" aria-hidden="true" />{{ sessionPhaseLabel(item.phase) }}</span>
          </span>
          <UiIcon v-if="selectedId === item.id" name="check" :size="13" />
        </button>
        <button type="button" class="delete-conversation" :aria-label="`删除对话 ${titleOf(item)}`" :title="`删除对话 ${titleOf(item)}`" :disabled="disabled || creating || !!deleting" @click="deleteConversation(item.id)">
          <UiIcon name="trash" :size="14" />
        </button>
      </li>
    </ul>

    <button type="button" class="new-conversation" :disabled="disabled || creating || !!deleting" :aria-busy="creating" title="新建独立项目对话，当前任务会继续执行" @click="createConversation">
      <UiIcon name="plus" :size="13" />{{ creating ? '新建中…' : '新建对话' }}
    </button>
    <div v-if="error" class="conversation-error" role="alert">
      <span>{{ error }}</span><button type="button" :disabled="loading" @click="emit('refresh')">刷新列表</button>
    </div>
  </div>
</template>

<style scoped>
.conversation-navigation {
  display: flex; flex-wrap: wrap; align-items: center; gap: 5px;
  min-width: 0; padding: 3px 12px; border-bottom: 1px solid var(--ide-divider, var(--border));
}
.conversation-trigger, .new-conversation {
  display: inline-flex; align-items: center; gap: 5px; min-height: 27px;
  padding: 3px 7px; border: 1px solid transparent; border-radius: 5px;
  color: var(--text-2); background: transparent; font-size: var(--fs-2xs);
}
.conversation-trigger {
  flex: 1 1 60px; min-width: 0; justify-content: space-between;
  color: var(--ide-selection-text, var(--accent)); background: var(--ide-selection, var(--accent-soft));
}
.current-title { flex: 1; min-width: 0; overflow: hidden; text-align: start; text-overflow: ellipsis; white-space: nowrap; }
.conversation-trigger:hover:not(:disabled), .conversation-trigger[aria-expanded="true"] { border-color: var(--border-strong); }
.conversation-trigger[aria-expanded="true"] > .ui-icon { transform: rotate(180deg); }
.new-conversation { flex: none; white-space: nowrap; }
.new-conversation:hover:not(:disabled) { color: var(--text); background: var(--hover); }

.conversation-list {
  position: fixed; z-index: 1400; box-sizing: border-box;
  margin: 0; padding: 4px; overflow: auto; overscroll-behavior: contain; scrollbar-width: thin;
  list-style: none; border: 1px solid var(--border-strong); border-radius: var(--dropdown-radius);
  background: var(--panel); box-shadow: var(--dropdown-shadow); color: var(--text);
}
.conversation-option { display: flex; align-items: center; gap: 2px; padding: 1px 2px; border-radius: var(--dropdown-option-radius); }
.conversation-option.selected { color: var(--ide-selection-text, var(--accent)); background: var(--ide-selection, var(--accent-soft)); }
.select-conversation, .delete-conversation {
  display: flex; align-items: center; gap: 6px; border: 0; border-radius: var(--dropdown-option-radius);
  background: transparent; color: inherit; font-size: var(--fs-xs);
}
.select-conversation { flex: 1; min-width: 0; min-height: 30px; padding: 5px 6px; text-align: start; }
.select-conversation:hover:not(:disabled) { background: var(--hover); }
.option-copy { flex: 1; min-width: 0; }
.option-title { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere; white-space: normal; }
.conversation-phase { display: flex; align-items: center; gap: 5px; color: var(--muted); font-size: var(--fs-2xs); }
.running-dot { width: 6px; height: 6px; flex: none; border-radius: 50%; background: var(--ok); }
.delete-conversation { flex: none; justify-content: center; width: 26px; height: 26px; padding: 0; color: var(--muted); }
.delete-conversation:hover:not(:disabled) { color: var(--err); background: var(--err-soft); }

button { cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
button:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.conversation-error { display: flex; align-items: center; gap: 8px; width: 100%; color: var(--err); font-size: var(--fs-2xs); }
.conversation-error span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.conversation-error button { flex: none; background: transparent; color: inherit; border: 0; text-decoration: underline; }
</style>
