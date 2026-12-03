<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  open: Boolean,
  visible: { type: Boolean, default: true },
  busy: Boolean,
  ariaLabel: { type: String, required: true },
  width: { type: Number, default: 500 },
})
const emit = defineEmits(['close'])
const modal = ref(null)
let trigger = null, backdropDown = false

function closeModal(restoreFocus = props.visible) {
  if (!modal.value?.open) return
  modal.value.close()
  if (restoreFocus && trigger?.isConnected) trigger.focus({ preventScroll: true })
  trigger = null
  backdropDown = false
}

async function syncModal() {
  if (!props.open || !props.visible) { closeModal(); return }
  await nextTick()
  const panel = modal.value
  const owner = panel?.parentElement?.closest('dialog')
  // A retained child can reopen together with its parent settings window.
  if (owner && !owner.open) await nextTick()
  if (!props.open || !props.visible || !panel?.isConnected || panel.open || (owner && !owner.open)) return
  trigger = panel.ownerDocument.activeElement
  panel.showModal()
}

function requestClose() {
  if (!props.busy) emit('close')
}

function outside(event) {
  if (event.target !== modal.value) return false
  const rect = modal.value.getBoundingClientRect()
  return event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom
}

function backdropClick(event) {
  if (backdropDown && outside(event)) requestClose()
  backdropDown = false
}

watch(() => [props.open, props.visible], syncModal, { flush: 'sync' })
onMounted(syncModal)
onBeforeUnmount(() => closeModal(false))
</script>

<template>
  <dialog ref="modal" class="settings-subdialog" :aria-label="ariaLabel" :aria-busy="busy || undefined"
    :style="{ '--subdialog-width': `${width}px` }" @cancel.prevent.stop="requestClose" @keydown.stop
    @pointerdown="backdropDown = outside($event)" @click="backdropClick">
    <slot v-if="open" />
  </dialog>
</template>

<style scoped>
.settings-subdialog { width: min(var(--subdialog-width), calc(100vw - 32px)); max-width: none; max-height: min(90vh, calc(100dvh - 32px)); padding: 0; border: 1px solid var(--border); border-radius: var(--r-lg); background: var(--panel); color: var(--text); box-shadow: var(--shadow-pop); overflow: auto; }
.settings-subdialog::backdrop { background: var(--overlay); }
</style>
