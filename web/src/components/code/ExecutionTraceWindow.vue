<script setup>
import { nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import UiIcon from '../ui/UiIcon.vue'
import ExecutionTrace from './ExecutionTrace.vue'

const props = defineProps({
  sessionId: { type: String, default: '' }, events: { type: Array, default: () => [] },
  busy: Boolean, loading: Boolean, error: { type: String, default: '' }, visible: { type: Boolean, default: true },
})
const emit = defineEmits(['retry'])
const titleId = useId(), modal = ref(null), trigger = ref(null), opened = ref(false)
let previousFocus = null, disposed = false

async function openTrace() {
  if (!props.sessionId || !props.visible || disposed) return
  previousFocus = document.activeElement
  opened.value = true
  await nextTick()
  if (!opened.value || !props.visible || disposed) return
  if (!modal.value.open) modal.value.showModal()
  modal.value.focus({ preventScroll: true })
}
function closeTrace(restore = true) {
  opened.value = false
  modal.value?.close()
  if (restore && previousFocus?.isConnected) previousFocus.focus({ preventScroll: true })
  previousFocus = null
}
function keepFocus(event) {
  if (event.key !== 'Tab') return
  const controls = [...(modal.value?.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], summary, [tabindex="0"]') || [])]
    .filter(node => node.getClientRects().length)
  const first = controls[0], last = controls.at(-1)
  if (!first) { event.preventDefault(); return }
  if (event.shiftKey && (document.activeElement === first || document.activeElement === modal.value)) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (document.activeElement === last || document.activeElement === modal.value)) { event.preventDefault(); first.focus() }
}
watch(() => props.sessionId, () => closeTrace(false), { flush: 'sync' })
watch(() => props.visible, visible => { if (!visible) closeTrace(false) })
onBeforeUnmount(() => { disposed = true; closeTrace(false) })
</script>

<template>
  <button ref="trigger" type="button" class="trace-window-trigger" aria-haspopup="dialog" :aria-expanded="opened" :disabled="!sessionId" @click="openTrace"><UiIcon name="history" :size="13" />轨迹</button>
  <Teleport to="body">
    <dialog ref="modal" class="trace-window" tabindex="-1" :aria-labelledby="titleId" @cancel.prevent="closeTrace()" @keydown.stop="keepFocus">
      <div v-if="opened" class="trace-window-shell">
        <header class="trace-window-heading">
          <div class="trace-window-identity"><span class="trace-window-symbol"><UiIcon name="history" :size="22" /></span><div><div class="trace-window-eyebrow">Plotline / 当前对话</div><h2 :id="titleId">执行轨迹</h2></div></div>
          <div class="trace-window-actions"><span class="trace-window-live">{{ busy ? '任务进行中' : '当前未执行' }}</span><button type="button" class="trace-window-close" aria-label="关闭执行轨迹" @click="closeTrace()"><UiIcon name="close" :size="18" /></button></div>
        </header>
        <div class="trace-window-body"><ExecutionTrace :key="sessionId" :events="events" :busy="busy" :loading="loading" :error="error" @retry="emit('retry')" /></div>
        <footer class="trace-window-footer">只读查看当前对话的执行记录，关闭窗口不会停止任务。</footer>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.trace-window-trigger { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; color: var(--accent); background: var(--accent-soft); border: 1px solid var(--accent-border); border-radius: 5px; padding: 4px 7px; font: inherit; cursor: pointer; min-height: 26px; }
.trace-window-trigger:disabled { opacity: .5; cursor: default; }
.trace-window { padding: 0; border: 1px solid var(--border-strong); border-radius: var(--r-lg); width: min(1180px, calc(100vw - 48px)); max-width: none; height: min(820px, calc(100dvh - 64px)); max-height: none; color: var(--text); background: var(--panel); box-shadow: var(--shadow-pop); overflow: hidden; }
.trace-window::backdrop { background: var(--overlay); }
.trace-window-shell { height: 100%; display: flex; flex-direction: column; min-height: 0; }
.trace-window-heading { padding: 20px 24px; display: flex; align-items: center; justify-content: space-between; gap: 14px; border-bottom: 1px solid var(--border); flex: none; }
.trace-window-identity, .trace-window-actions { display: flex; align-items: center; gap: 12px; min-width: 0; }
.trace-window-symbol { width: 42px; height: 42px; display: grid; place-items: center; flex: none; border: 1px solid var(--accent-border); color: var(--accent); background: var(--accent-soft); border-radius: 11px; }
.trace-window-eyebrow { font-size: 10px; color: var(--muted); letter-spacing: .08em; font-weight: 600; }
.trace-window-heading h2 { margin: 3px 0 0; font-size: 20px; font-weight: 650; line-height: 1.3; }
.trace-window-live { font-size: 11px; color: var(--muted); }
.trace-window-close { display: inline-flex; align-items: center; justify-content: center; padding: 6px; width: 32px; min-height: 32px; background: transparent; border: 1px solid transparent; border-radius: 6px; color: var(--text-2); cursor: pointer; }
.trace-window-close:hover { background: var(--hover); }
.trace-window-trigger:focus-visible, .trace-window-close:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.trace-window-body { display: flex; flex: 1; min-height: 0; min-width: 0; }
.trace-window-footer { flex: none; border-top: 1px solid var(--border); padding: 10px 16px; color: var(--muted); font-size: var(--fs-2xs); line-height: 1.6; }
@media (max-width: 650px) { .trace-window { width: calc(100vw - 16px); height: calc(100dvh - 16px); border-radius: 10px; }.trace-window-heading { padding: 13px 14px; gap: 8px; }.trace-window-identity { gap: 8px; }.trace-window-symbol { width: 34px; height: 34px; border-radius: 8px; }.trace-window-heading h2 { font-size: 17px; }.trace-window-eyebrow { font-size: 9px; }.trace-window-live { display: none; }.trace-window-footer { padding: 8px 12px; } }
</style>
