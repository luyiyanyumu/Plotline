<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../../api.js'
import { MODEL_CHANGE_EVENT, MODEL_REVISION_KEY } from '../../lib/modelChangeEvents.js'
import UiIcon from '../ui/UiIcon.vue'

const props = defineProps({
  sessionId: { type: String, required: true },
  visible: { type: Boolean, default: true },
  usageTitle: { type: String, default: '' },
  cacheRate: { type: String, default: '' },
  busy: Boolean,
  historyLoading: Boolean,
  observedModel: { type: String, default: '' },
  settlement: { type: Object, default: null },
})

const context = ref(null)
const contextUnavailable = ref(false)
const balance = ref(null)
const balanceState = ref('')
const balanceLoading = ref(false)
let contextRequest, balanceRequest, refreshTimer
let contextQueued = false

const integer = value => Number.isSafeInteger(value) && value >= 0
const number = value => value.toLocaleString('zh-CN')
const contextLabel = computed(() => {
  const current = context.value
  if (!current) return contextUnavailable.value ? '上下文暂不可用' : ''
  const used = `上下文约 ${number(current.effective)}`
  if (current.capacity_known === false || !integer(current.window) || !current.window) return `${used} Token`
  const rate = (current.effective / current.window * 100).toFixed(1)
  return `${used} / ${number(current.window)}（${rate}%）`
})
const contextTitle = computed(() => {
  const current = context.value
  const inputLimit = current?.input_limit
  const reserve = integer(inputLimit) && inputLimit > 0 && current?.capacity_known !== false && inputLimit < current.window
    ? `，预留输出空间后可输入 ${number(inputLimit)} Token` : ''
  return `根据当前模型和会话估算下一次请求的输入占用${reserve}。`
})
const balanceLabel = computed(() => {
  if (!balanceState.value) return ''
  const amounts = Array.isArray(balance.value?.balances)
    ? balance.value.balances.map(item => `${item.currency} ${item.total_balance}`).join(' · ') : ''
  if (!amounts) return `DeepSeek 余额${balanceLoading.value ? '查询中…' : '暂不可用'}`
  if (balanceState.value === 'unavailable') return `DeepSeek 余额 ${amounts}（未更新）`
  return `DeepSeek 余额 ${amounts}${balance.value.is_available === false ? '（账户不可用）' : ''}`
})
const balanceTitle = computed(() => {
  const timestamp = Date.parse(balance.value?.fetched_at || '')
  const updated = Number.isFinite(timestamp) ? ` · 更新于 ${new Date(timestamp).toLocaleString('zh-CN')}` : ''
  return `DeepSeek 官方 API 返回的账户余额${updated}`
})

function canLoad() {
  return props.visible && Boolean(props.sessionId) && !props.historyLoading
}

async function loadContext() {
  if (!canLoad()) return
  if (contextRequest) { contextQueued = true; return }
  const controller = new AbortController()
  contextRequest = controller
  try {
    const result = await api.sessionContext(props.sessionId, { signal: controller.signal })
    if (contextRequest !== controller) return
    context.value = integer(result?.effective) ? result : null
    contextUnavailable.value = !context.value
  } catch (error) {
    if (contextRequest !== controller) return
    contextUnavailable.value = error?.status !== 404
    context.value = null
  } finally {
    if (contextRequest === controller) {
      contextRequest = null
      if (contextQueued) { contextQueued = false; void loadContext() }
    }
  }
}

async function refreshBalance(refresh = false) {
  if (!canLoad() || balanceRequest) return
  const controller = new AbortController()
  balanceRequest = controller
  balanceLoading.value = true
  try {
    const result = await api.sessionModelBalance(props.sessionId, { signal: controller.signal, refresh })
    if (balanceRequest !== controller) return
    if (result?.status === 'ok') {
      balance.value = result
      balanceState.value = 'ok'
    } else if (result?.status === 'unavailable') {
      balanceState.value = 'unavailable'
    } else {
      balance.value = null
      balanceState.value = ''
    }
  } catch {
    if (balanceRequest === controller && balanceState.value) balanceState.value = 'unavailable'
  } finally {
    if (balanceRequest === controller) {
      balanceRequest = null
      balanceLoading.value = false
    }
  }
}

function scheduleRefresh() {
  if (!canLoad()) return
  clearTimeout(refreshTimer)
  refreshTimer = setTimeout(() => { void loadContext(); void refreshBalance() }, 40)
}

function stopRequests() {
  clearTimeout(refreshTimer)
  contextRequest?.abort()
  balanceRequest?.abort()
  contextRequest = balanceRequest = null
  contextQueued = false
  balanceLoading.value = false
}

function changeModel() {
  stopRequests()
  context.value = balance.value = null
  contextUnavailable.value = false
  balanceState.value = ''
  scheduleRefresh()
}

function watchStorage(event) {
  if (event.key === MODEL_REVISION_KEY || event.key === null) changeModel()
}

watch(() => props.sessionId, changeModel, { flush: 'sync' })
watch(() => props.visible, visible => {
  if (visible) scheduleRefresh()
  else stopRequests()
}, { immediate: true })
watch(() => props.observedModel, (model, previous) => {
  if (model && previous && model !== previous && model !== context.value?.model) changeModel()
})
// A completion or a replay can change the next context even when usage is zero.
watch(() => [props.historyLoading, props.busy, props.settlement], ([loading, busy, settlement], [wasLoading, wasBusy, wasSettled]) => {
  if ((!loading && wasLoading) || (!busy && wasBusy) || (settlement && settlement !== wasSettled)) scheduleRefresh()
})
onMounted(() => {
  window.addEventListener(MODEL_CHANGE_EVENT, changeModel)
  window.addEventListener('storage', watchStorage)
})
onBeforeUnmount(() => {
  stopRequests()
  window.removeEventListener(MODEL_CHANGE_EVENT, changeModel)
  window.removeEventListener('storage', watchStorage)
})
</script>

<template>
  <div v-if="cacheRate || contextLabel || balanceLabel" class="session-usage" aria-label="会话用量">
    <span v-if="cacheRate" class="usage-cache-rate" :title="usageTitle">缓存命中 <strong>{{ cacheRate }}</strong></span>
    <span v-if="contextLabel" class="usage-context" :title="contextTitle">{{ contextLabel }}</span>
    <span v-if="balanceLabel" class="usage-balance" :title="balanceTitle">
      <span role="status">{{ balanceLabel }}</span>
      <button type="button" aria-label="刷新 DeepSeek 余额" title="刷新 DeepSeek 余额" :disabled="balanceLoading" @click="refreshBalance(true)">
        <UiIcon name="refresh" :size="12" />
      </button>
    </span>
  </div>
</template>

<style scoped>
.session-usage {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 1px 10px;
  min-width: 0;
  padding: 3px 12px;
  border-bottom: 1px solid var(--ide-divider, var(--border));
  color: var(--muted);
  font-size: var(--fs-2xs);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.usage-cache-rate strong { color: var(--text-2); font-weight: var(--fw-medium); }
.usage-balance { display: inline-flex; align-items: center; gap: 2px; min-width: 0; }
.usage-balance button {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 4px;
  padding: 0;
  color: var(--muted);
  background: none;
}
.usage-balance button:hover:not(:disabled) { color: var(--text); background: var(--hover); }
.usage-balance button:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.usage-balance button:disabled { opacity: .5; }
</style>
