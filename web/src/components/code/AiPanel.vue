<script setup>
import UiIcon from '../ui/UiIcon.vue'
import BackgroundAgentTasks from './BackgroundAgentTasks.vue'
import ConversationTabs from './ConversationTabs.vue'
import ModelSelector from './ModelSelector.vue'
import ApprovalRequest from '../ApprovalRequest.vue'
import QuestionRequest from '../QuestionRequest.vue'
import ToolExplanation from '../ToolExplanation.vue'
import ExecutionTraceWindow from './ExecutionTraceWindow.vue'
import AgentDeliveredFiles from './AgentDeliveredFiles.vue'
import SessionUsage from './SessionUsage.vue'
// Each root dialogue owns its composer; workers remain background operations.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useAgentSession, buildToolCards, summarizeToolArgs } from '../../composables/useAgentSession.js'
import { useComposerAttachments } from '../../composables/useComposerAttachments.js'
import { eventTime, sessionPresentation, internalMessagePresentation, incompleteCompletion } from '../../lib/sessionPresentation.js'
import { teamNoticePresentation } from '../../lib/agentTeam.js'
import { renderMarkdown } from '../../lib/markdown.js'
import { shouldSendMessage, usePreferences } from '../../lib/preferences.js'

const { preferences } = usePreferences()
const composing = ref(false)
const sendHint = computed(() => preferences.sendKey === 'ctrl-enter' ? 'Ctrl / ⌘ + Enter 发送 · Enter 换行' : 'Enter 发送 · Shift+Enter 换行')
function onComposerKeydown(event) {
  if (!shouldSendMessage(event, preferences.sendKey, composing.value)) return
  event.preventDefault()
  send()
}

const props = defineProps({
  sessionId: { type: String, default: '' },
  fileContext: { type: Object, default: null },   // { path, start_line, end_line }
  codeContext: { type: Object, default: null },   // 结构坐标（服务端据此渲染事实块）
  pendingPrompt: { type: String, default: '' },   // 导图节点「问 AI」塞进来的问题
  writable: { type: Boolean, default: false },    // 会话是否可写（决定空态怎么说明能力）
  selectionText: { type: String, default: '' },
  team: { type: Object, default: null },
  agentId: { type: String, default: '' },
  teamLoading: { type: Boolean, default: false },
  teamError: { type: String, default: '' },
  teamActing: { type: String, default: '' },
  visible: { type: Boolean, default: true },
  projectChat: { type: Boolean, default: false },
  draftScope: { type: String, default: '' },
  conversations: { type: Array, default: () => [] },
  conversationId: { type: String, default: '' },
  conversationsEnabled: { type: Boolean, default: false },
  conversationCreating: { type: Boolean, default: false },
  conversationDeleting: { type: String, default: '' },
  conversationLoading: { type: Boolean, default: false },
  conversationError: { type: String, default: '' },
})
const emit = defineEmits(['clear-context', 'consume-prompt', 'open-review', 'review-refresh', 'team-refresh', 'agent-stop', 'sent', 'assistant-complete', 'conversation-select', 'conversation-create', 'conversation-delete', 'conversation-refresh', 'open-settings'])

const s = useAgentSession()
const input = ref('')
const modelSelector = ref(null)
const codeComposer = ref(null)
function focusComposer() {
  return nextTick(() => codeComposer.value?.focus())
}
defineExpose({ focusComposer })
const modelChangeNotice = ref('')
watch(() => props.sessionId, () => { modelChangeNotice.value = '' })
const listEl = ref(null)
const toolOpen = ref({})
const includeContext = ref(true)
const drafts = new Map()
const dialogueViews = new Map()
const draftStorageError = ref('')
function draftKey(id, scope = props.draftScope) { return `code-agent-composer-v1:${encodeURIComponent(scope || 'local')}:${encodeURIComponent(id || '')}` }
const filePicker = ref(null)
const attachments = useComposerAttachments(() => props.sessionId ? draftKey(props.sessionId) : '')
const { pending: pendingAttachments, uploading: uploadingAttachments, error: attachmentError } = attachments
function pickAttachments(event) {
  attachments.add(event.target.files)
  event.target.value = ''
}
function readDraft(id, scope = props.draftScope) {
  if (!id) return ''
  const key = draftKey(id, scope)
  if (drafts.has(key)) return drafts.get(key)
  try {
    const value = typeof localStorage === 'undefined' ? '' : localStorage.getItem(key) || ''
    drafts.set(key, value)
    return value
  } catch { return '' }
}
function saveDraft(id, value, scope = props.draftScope) {
  if (!id) return
  drafts.set(draftKey(id, scope), value)
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(draftKey(id, scope), value)
    draftStorageError.value = ''
  } catch { draftStorageError.value = '浏览器无法保存草稿，当前页面内仍会保留。' }
}
input.value = readDraft(props.sessionId)
// Synchronous storage keeps the latest keystroke on refresh; editor recovery has
// a separate key and is never read or modified by dialogue navigation.
watch(input, value => saveDraft(props.sessionId, value), { flush: 'sync' })
const questionDrafts = ref({})
const activeQuestionId = ref('')
const questionErrors = ref({})
const questionGroups = computed(() => s.questions?.value || [])
const pendingQuestions = computed(() => s.pendingQuestions?.value || questionGroups.value.filter(group => group.status === 'pending'))
function questionKey(group) { return `${props.sessionId}:${group.id || group.question_id}` }
function questionDraft(group) { return questionDrafts.value[questionKey(group)] || {} }
function saveQuestionDraft(group, draft) { questionDrafts.value = { ...questionDrafts.value, [questionKey(group)]: draft } }
function questionError(group) { return questionErrors.value[questionKey(group)] || '' }
const questionNotices = computed(() => questionGroups.value.filter(group => questionError(group)).map(group => ({ group, key: questionKey(group), text: questionError(group) })))
const questionStateError = computed(() => s.questionError?.value && !questionNotices.value.some(notice => notice.text === s.questionError.value) ? s.questionError.value : '')
async function submitQuestion(group, answers, dismiss = false) {
  if (s.questionSubmitting?.value || group.status !== 'pending') return false
  const sessionId = props.sessionId, key = questionKey(group)
  activeQuestionId.value = group.id || group.question_id
  questionErrors.value = { ...questionErrors.value, [key]: '' }
  const result = dismiss ? await s.dismissQuestions?.(activeQuestionId.value) : await s.answerQuestions?.(activeQuestionId.value, answers)
  if (props.sessionId === sessionId && result === false && s.questionError?.value) questionErrors.value = { ...questionErrors.value, [key]: s.questionError.value }
  return result
}
function answerQuestion(group, answers) { return submitQuestion(group, answers) }
function dismissQuestion(group) { return submitQuestion(group, null, true) }
watch(() => s.teamRevision?.value, () => emit('team-refresh', s.teamChange?.value || {}))
watch(() => s.streamState?.value, state => { if (state === 'open') emit('team-refresh', {}) })
function chooseAgent(id) {
  emit('team-refresh', {})
  if (id === props.sessionId) { void s.refreshApproval?.(); void s.refreshQuestions?.() }
}
function refreshApprovals() { void s.refreshApproval?.(); emit('team-refresh', {}) }
watch(() => questionGroups.value.map(group => `${group.id || group.question_id}:${group.status}`).join(','), () => emit('team-refresh', {}))
const cacheHitRate = computed(() => {
  const usage = s.usage?.value
  if (!Number.isSafeInteger(usage?.input) || usage.input <= 0 || !Number.isSafeInteger(usage.cached) || usage.cached < 0 || usage.cached > usage.input) return ''
  return `${(usage.cached / usage.input * 100).toFixed(1)}%`
})
const usageTitle = computed(() => {
  const usage = s.usage?.value || {}
  const input = Number(usage.input) || 0
  const cached = Math.min(input, Number(usage.cached) || 0)
  const execution = s.lastExecutionUsage?.value
  const detail = execution?.usage
    ? ` 最近执行：输入 ${Number(execution.usage.input_tokens || 0).toLocaleString()}，输出 ${Number(execution.usage.output_tokens || 0).toLocaleString()}，${Number(execution.model_responses || 0)} 轮模型响应，${Number(execution.duration_seconds || 0).toFixed(1)} 秒。`
    : ''
  return `当前会话已记录轮次的累计用量，含已结算的失败与取消；当前任务预算单独计算。未缓存输入 ${Math.max(0, input - cached).toLocaleString()}，缓存命中率 ${cacheHitRate.value || '暂无数据'}。缓存已包含在输入中，不额外相加；此处不是费用金额。${detail}`
})

watch(
  () => [props.sessionId, props.draftScope],
  async ([id, scope], [previous, previousScope]) => {
    if (previous) {
      saveDraft(previous, input.value, previousScope)
      dialogueViews.set(draftKey(previous, previousScope), { tools: toolOpen.value, stick: stickBottom.value, scroll: listEl.value?.scrollTop || 0, context: includeContext.value })
    }
    input.value = readDraft(id, scope)
    const view = dialogueViews.get(draftKey(id, scope))
    activeQuestionId.value = ''
    toolOpen.value = view?.tools || {}
    includeContext.value = view?.context ?? true
    stickBottom.value = view?.stick ?? true
    await s.load(id || '')
    if (props.sessionId !== id || props.draftScope !== scope || !view || view.stick) return
    await nextTick()
    if (props.sessionId === id && props.draftScope === scope && listEl.value) listEl.value.scrollTop = view.scroll
  },
  { immediate: false }
)
// Do not start requests before all state used by session changes exists.
onBeforeUnmount(() => { saveDraft(props.sessionId, input.value); drafts.clear(); dialogueViews.clear(); questionDrafts.value = {}; questionErrors.value = {} })

// 导图节点提问：直接填进输入框（不自动发送）——让用户先看一眼带了什么上下文再决定
watch(
  () => props.pendingPrompt,
  (text) => {
    if (!text) return
    input.value = text
    emit('consume-prompt')
  }
)

const cards = computed(() => buildToolCards(s.timeline.value))
const currentAgent = computed(() => [props.team?.lead, ...(props.team?.agents || [])].find(agent => agent?.session_id === props.sessionId))
const approvalReadonly = computed(() => currentAgent.value?.effective_permission
  ? currentAgent.value.effective_permission === 'read-only' : !props.writable)
const currentPhase = computed(() => {
  if (pendingQuestions.value.length) return 'waiting_question'
  const phase = s.phase.value === 'waiting_question' ? 'tools' : s.phase.value
  const agent = currentAgent.value
  if (phase === 'waiting_approval' || phase === 'preparing_context' || phase === 'model' || phase === 'model_streaming') return phase
  if (agent?.state === 'queued') return 'queued'
  if (agent?.state === 'waiting') return agent.pending_approval ? 'waiting_approval' : agent.phase === 'waiting_question' ? phase || 'tools' : 'waiting_children'
  return phase || (s.busy.value ? agent?.phase === 'waiting_question' ? 'tools' : agent?.phase || '' : '')
})
const modelStatus = computed(() => sessionPresentation(s.timeline.value, {
  busy: s.busy.value,
  phase: currentPhase.value,
  banner: s.banner.value,
  submissionError: s.submissionError?.value || '',
  recoveredThroughSeq: s.recoveredThroughSeq?.value || 0,
  bannerDismissed: s.bannerDismissed?.value || false,
}))
let seenProposals = new Set()
watch(cards, list => {
  for (const card of list) {
    if (card.name === 'propose_edit' && card.state === 'ok' && !seenProposals.has(card.id)) {
      seenProposals.add(card.id)
      emit('review-refresh')
    }
  }
})
watch(() => props.sessionId, () => { seenProposals = new Set() })
function prepareAction(action) {
  if (!props.fileContext) return
  const location = `${props.fileContext.path}:${props.codeContext?.start || props.fileContext.start_line || 1}-${props.codeContext?.end || props.fileContext.end_line || 1}`
  const selected = props.selectionText ? `\n当前选中片段：\n${props.selectionText}\n` : ''
  const request = action === 'explain' ? `解释 ${location} 的逻辑、调用关系和潜在问题，引用项目内的文件与行号。` : action === 'tests' ? `为 ${location} 生成有意义的测试，沿用项目已有测试框架。` : `优化 ${location} 的逻辑，先说明问题与改法。`
  input.value = request + selected + (action === 'explain' ? '' : '\n先读取磁盘文件确认最新版本，再用 propose_edit 提交待审差异。已有文件用精确替换，新建测试文件用 content；提交提案后提示我到修改面板审查。')
  nextTick(() => listEl.value?.parentElement?.querySelector('textarea')?.focus())
}
const toolCardsById = computed(() => {
  const map = new Map()
  for (const c of cards.value) map.set(c.id, c)
  return map
})
function fullToolArgs(value) {
  if (typeof value === 'string') {
    try { value = JSON.parse(value) } catch { return value || '（无参数）' }
  }
  if (value == null) return '（无参数）'
  if (typeof value === 'object' && !Array.isArray(value) && typeof value.command === 'string') {
    const { command, ...rest } = value
    return command + (Object.keys(rest).length ? `\n\n其他参数\n${JSON.stringify(rest, null, 2)}` : '')
  }
  return typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value)
}

// The short timeline may evict an old question_request while question history
// retains its terminal record. Keep those records in a collapsed archive rather
// than appending them after every new response or replay.
const archivedQuestions = computed(() => {
  const requests = new Set(s.timeline.value.filter(event => event.type === 'question_request').map(event => event.payload?.question_id))
  const seen = new Set()
  return questionGroups.value.filter(group => {
    const id = group.id || group.question_id
    if (!id || group.status === 'pending' || requests.has(id) || seen.has(id)) return false
    seen.add(id)
    return true
  })
})

/** 渲染对话、工具卡和每轮回复交付的文件。 */
const messages = computed(() => {
  const out = [], seenQuestions = new Set()
  // Keep the first result's key while moving the files below the completed reply.
  let deliveryKey = '', delivered = new Map()
  function appendDelivery(pending = false) {
    if (!delivered.size) return
    out.push({ kind: 'artifacts', key: deliveryKey, files: [...delivered.values()], pending })
    delivered = new Map()
  }
  for (const ev of s.timeline.value) {
    if (ev.type === 'user_message') {
      const internal = internalMessagePresentation(ev)
      if (!internal) appendDelivery()
      out.push(internal ? { kind: 'internal', key: `u${ev.seq}`, ...internal } : { kind: 'user', key: `u${ev.seq}`, text: ev.payload?.text || '',
        attachments: Array.isArray(ev.payload?.attachments) ? ev.payload.attachments : [] })
    } else if (ev.type === 'assistant_message') {
      const calls = (ev.payload?.tool_calls || []).filter(c => c.name !== 'ask_user_question').map((c) => c.id)
      out.push({ kind: 'assistant', key: `a${ev.seq}`, text: ev.payload?.text || '', calls })
    } else if (ev.type === 'done') {
      out.push({ kind: 'done', key: `d${ev.seq}`, text: ev.payload?.text || '', stop: ev.payload?.stop_reason, incomplete: incompleteCompletion(ev.payload) })
      appendDelivery()
    } else if (ev.type === 'tool_result' && Array.isArray(ev.payload?.artifacts)) {
      for (const file of ev.payload.artifacts) {
        if (typeof file?.filename !== 'string' || !file.filename.trim()) continue
        if (!delivered.size) deliveryKey = `f${ev.seq}`
        delivered.set(file.filename, file)
      }
    } else if (ev.type === 'error') {
      const internal = internalMessagePresentation(ev)
      out.push(internal ? { kind: 'internal', key: `e${ev.seq}`, ...internal } : { kind: 'error', key: `e${ev.seq}`, text: ev.payload?.message || '发生错误',
        historical: modelStatus.value.historicalErrors.has(ev.seq), when: eventTime(ev.ts) })
    } else if (ev.type === 'session_meta' && ev.payload?.team_notice) {
      const receipt = teamNoticePresentation(ev.payload.team_notice)
      if (receipt) out.push({ kind: 'team-notice', key: `n${ev.seq}`, ...receipt })
    } else if (ev.type === 'question_request') {
      const group = questionGroups.value.find(value => (value.id || value.question_id) === ev.payload?.question_id)
      if (group && group.status !== 'pending' && !seenQuestions.has(group.id || group.question_id)) { seenQuestions.add(group.id || group.question_id); out.push({ kind: 'question', key: `q${ev.seq}`, group }) }
    }
  }
  appendDelivery(true)
  return out
})
const streamingInDelivery = computed(() => messages.value.at(-1)?.pending === true)

// Completed style replies reuse this session's event stream. Streaming fragments
// and ordinary coding replies never become design commands; the canvas validates
// request/selector identity and waits for a human to apply the proposed styles.
let seenStyleReplies = new Set()
watch(() => props.sessionId, () => { seenStyleReplies = new Set() })
watch(messages, list => {
  for (const message of list) {
    if (!['assistant', 'done'].includes(message.kind) || (message.calls?.length) ||
        (message.kind === 'done' && message.incomplete)) continue
    const text = message.text
    if (!text || text.length > 24000 || !/"kind"\s*:\s*"frontend-style"/.test(text)) continue
    const key = `${props.sessionId}:${text}`
    if (seenStyleReplies.has(key)) continue
    seenStyleReplies.add(key)
    if (seenStyleReplies.size > 100) seenStyleReplies.delete(seenStyleReplies.values().next().value)
    emit('assistant-complete', { sessionId: props.sessionId, text, seq: message.key })
  }
})

//: 只有"用户本来就在底部"时才自动跟随（同 ChatView）：
//: 否则流式输出期间往上翻会被反复拽回底部。
const stickBottom = ref(true)
void s.load(props.sessionId || '')

function onListScroll() {
  const el = listEl.value
  if (!el) return
  stickBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight <= 48
}

function scrollDown(force = false) {
  if (!force && !stickBottom.value) return
  nextTick(() => {
    const el = listEl.value
    if (!el) return
    el.scrollTop = el.scrollHeight
    stickBottom.value = true
  })
}
watch(() => [messages.value.length, messages.value.at(-1)?.files?.length, s.streaming.value], () => scrollDown())

const canSend = computed(() => !!props.sessionId && Boolean(input.value.trim() || pendingAttachments.value.length) &&
  !uploadingAttachments.value && !s.busy.value && !s.webPending?.value && !pendingQuestions.value.length && !s.historyLoading.value && !s.historyError.value)

async function send() {
  if (input.value.trim() === '/model' && props.sessionId && !pendingAttachments.value.length) {
    input.value = ''
    await modelSelector.value?.open()
    return
  }
  if (!canSend.value) return
  const draft = input.value
  const text = draft.trim() ? draft : '请查看附带的文件。'
  const sessionId = props.sessionId
  const scope = props.draftScope
  // 结构坐标随消息发给服务端：由它从符号索引渲染成事实块（只进模型 prompt，
  // 展示文本仍是用户原文）。这样模型看到的是"文件:行 + 签名 + 被谁引用"，
  // 而不是让模型自己去猜用户在指什么。
  const ctx = includeContext.value ? { ...props.codeContext } : {}
  let uploaded
  if (pendingAttachments.value.length) {
    uploaded = await attachments.upload(sessionId)
    if (!uploaded || props.sessionId !== sessionId || props.draftScope !== scope || !canSend.value) return
  }
  scrollDown(true)
  if (input.value === draft) input.value = ''
  // 联网开关也跟着走（M19）：关着时后端不会把 web_search/web_fetch 暴露给模型
  const sent = await s.send(text, { ...(uploaded ? { attachments: uploaded.files } : {}), codeContext: ctx, web: s.web.value })
  if (sent && uploaded) attachments.complete(uploaded)
  if (sent && props.sessionId === sessionId) emit('sent')
  if (!sent && draft && !readDraft(sessionId, scope)) {
    saveDraft(sessionId, draft, scope)
    if (!input.value && props.sessionId === sessionId && props.draftScope === scope) input.value = draft
  }
}

/** 不可用时保留检测入口，原因直接显示在输入区。 */
const webFeedback = ref(false)
const webAvailable = computed(() => s.webInfo.value?.available !== false)
const webTitle = computed(() => [s.webHint.value, !webAvailable.value && s.webInfo.value?.how_to].filter(Boolean).join(' · '))
const webFeedbackText = computed(() => s.webPending.value ? '正在更新联网设置…' : s.webLoading.value ? '正在重新检测联网能力…'
  : s.webError.value || s.webHint.value)
async function toggleWeb() {
  if (s.webPending.value) return
  webFeedback.value = true
  if (await s.setWeb(!s.web.value)) webFeedback.value = false
}
async function recheckWeb() { if (!s.webPending?.value) await s.refreshWebInfo() }
function modelSelected() {
  modelChangeNotice.value = '模型与推理强度已保存，下一次请求生效。'
  void s.refreshWebInfo()
}
watch(() => props.sessionId, () => { webFeedback.value = false })
watch(() => props.visible, (visible, previous) => { if (visible && previous === false && props.sessionId) void s.refreshWebInfo() })

function toggleTool(id) {
  toolOpen.value = { ...toolOpen.value, [id]: !toolOpen.value[id] }
}

const STATE_LABEL = { running: '执行中', ok: '完成', denied: '被拒绝', error: '失败' }
</script>

<template>
  <div class="ai" :class="{ 'has-approval': !!s.approval.value, 'has-questions': !!pendingQuestions.length }">
    <div class="ai-meta">
      <div class="assistant-header">
        <UiIcon name="sparkles" :size="15" class="assistant-icon" />
        <span class="title">{{ projectChat ? '项目对话' : '代码助手' }}</span>
        <div v-if="sessionId" class="connection-status">
          <span class="connection-label" :class="s.streamState.value">
            <span class="dot" aria-hidden="true" />
            会话{{ s.streamState.value === 'open' ? '已连接' : s.streamState.value === 'closed' ? '已断开' : '连接中' }}
          </span>
          <span :class="modelStatus.state">{{ modelStatus.label }}</span>
        </div>
        <button v-if="s.busy.value" class="ghost danger-text" @click="s.stop()">停止</button>
      </div>
      <ConversationTabs v-if="conversationsEnabled" :conversations="conversations" :selected-id="conversationId" :creating="conversationCreating" :deleting="conversationDeleting" :loading="conversationLoading" :disabled="!sessionId" :error="conversationError" @select="emit('conversation-select', $event)" @create="emit('conversation-create')" @delete="emit('conversation-delete', $event)" @refresh="emit('conversation-refresh')" />
      <BackgroundAgentTasks v-if="sessionId" :key="sessionId" :team="team" :selected-id="sessionId" :loading="teamLoading" :error="teamError" :acting="teamActing" :visible="visible" @refresh="refreshApprovals" @stop="emit('agent-stop', $event)">
        <template #tools>
          <ExecutionTraceWindow :session-id="sessionId" :events="s.timeline.value" :busy="s.busy.value" :loading="s.historyLoading.value" :error="s.historyError.value" :visible="visible" @retry="s.load(sessionId)" />
          <button class="ghost review-entry" @click="emit('open-review')">查看修改</button>
        </template>
      </BackgroundAgentTasks>
      <SessionUsage v-if="sessionId" :key="sessionId" :session-id="sessionId" :visible="visible"
        :usage-title="usageTitle" :cache-rate="cacheHitRate" :busy="s.busy.value"
        :history-loading="s.historyLoading.value" :observed-model="s.modelName.value" :settlement="s.lastExecutionUsage?.value" />
    </div>

    <div v-if="!sessionId" class="muted empty no-session"><span class="welcome-icon"><UiIcon name="sparkles" :size="26" /></span><strong>与你一起理解代码</strong><p>打开项目后，可以解释代码、梳理依赖或提出修改。</p></div>

    <template v-else>
      <div class="conversation-body">
      <div ref="listEl" class="list" @scroll.passive="onListScroll">
        <div v-if="s.historyLoading.value" class="muted thinking" role="status">正在读取会话记录…</div>
        <div v-if="s.historyError.value" class="history-load-error" role="alert"><span>读取会话记录失败：{{ s.historyError.value }}</span><button class="ghost" :disabled="s.historyLoading.value" @click="s.load(sessionId)">重新读取</button></div>
        <details v-if="archivedQuestions.length" :key="sessionId" class="archived-question-history" aria-label="历史提问">
          <summary>历史提问（{{ archivedQuestions.length }}）</summary>
          <div class="archived-question-items"><QuestionRequest v-for="group in archivedQuestions" :key="questionKey(group)" :group="group" :draft="questionDraft(group)" :error="questionError(group)" /></div>
        </details>
        <div v-if="!messages.length && !s.busy.value && !s.historyLoading.value && !s.historyError.value" class="muted empty">
          <strong>从当前项目开始</strong>
          <p>让{{ projectChat ? '项目助手' : '代码助手' }}解释代码、提出修改或运行测试。后台子任务的结果会汇总到当前对话。</p>
          <p class="empty-sub">{{ writable ? '当前执行可写。' : '当前执行只读，可提交待审修改。' }}需要授权的操作会请求批准，修改建议可在「修改」中逐块审查。</p>
        </div>

        <div v-for="m in messages" :key="m.key" class="msg" :class="m.kind">
          <details v-if="m.kind === 'internal'" class="internal-message" aria-label="系统过程">
            <summary><span>{{ m.label }}</span><span v-if="m.summary !== m.label"> · {{ m.summary }}</span></summary>
            <pre>{{ m.text }}</pre>
          </details>
          <template v-else-if="m.kind === 'user'">
            <div v-if="!m.attachments.length" class="bubble user">{{ m.text }}</div>
            <div v-else class="bubble user">
              <div v-if="m.text">{{ m.text }}</div>
              <ul class="message-attachments" aria-label="已发送附件">
                <li v-for="attachment in m.attachments" :key="attachment.path" :title="attachment.name"><UiIcon name="file" :size="13" /><span>{{ attachment.name }}</span></li>
              </ul>
            </div>
          </template>

          <template v-else-if="m.kind === 'assistant'">
            <div v-if="m.text" class="bubble assistant markdown-body" v-html="renderMarkdown(m.text)" />
            <div v-for="cid in m.calls" :key="cid" class="tool">
              <ToolExplanation v-if="toolCardsById.has(cid)" :explanation="toolCardsById.get(cid)?.explanation" :expanded="!!toolOpen[cid]" />
              <p v-else class="tool-pending-explanation">{{ s.busy.value ? '正在接收执行前说明…' : '历史记录缺少工具派发信息，无法确认是否执行。' }}</p>
              <button v-if="toolCardsById.has(cid)" class="tool-head" type="button" :aria-expanded="!!toolOpen[cid]" :aria-label="`${toolOpen[cid] ? '收起' : '展开'} ${toolCardsById.get(cid)?.name || 'tool'} 执行说明和结果`" @click="toggleTool(cid)">
                <span class="caret" :class="{ open: toolOpen[cid] }">▸</span>
                <span class="tool-name mono">{{ toolCardsById.get(cid)?.name || 'tool' }}</span>
                <span class="tool-args mono">{{ summarizeToolArgs(toolCardsById.get(cid)?.args) }}</span>
                <span class="tool-state" :class="toolCardsById.get(cid)?.state">
                  {{ STATE_LABEL[toolCardsById.get(cid)?.state] || '' }}
                </span>
              </button>
              <div v-if="toolOpen[cid]" class="tool-details">
                <div class="tool-section"><strong>完整命令与参数</strong><pre class="tool-parameters">{{ fullToolArgs(toolCardsById.get(cid)?.args) }}</pre></div>
                <div class="tool-section"><strong>实际执行结果<span v-if="toolCardsById.get(cid)?.state"> · {{ STATE_LABEL[toolCardsById.get(cid)?.state] || '' }}</span></strong><pre class="tool-result">{{ toolCardsById.get(cid)?.result || (toolCardsById.get(cid)?.state === 'running' ? '（等待结果）' : '（工具未返回内容）') }}</pre></div>
              </div>
              <button v-if="toolCardsById.get(cid)?.name === 'propose_edit' && toolCardsById.get(cid)?.state === 'ok'" class="review-link" @click="emit('open-review')">审查这次修改 →</button>
            </div>
          </template>

          <template v-else-if="m.kind === 'done'">
            <div v-if="m.text" class="bubble assistant markdown-body" v-html="renderMarkdown(m.text)" />
            <div v-if="m.incomplete" class="tag warn" role="status" :title="m.stop || ''">{{ m.incomplete.label }}</div>
          </template>

          <template v-else-if="m.kind === 'artifacts'">
            <div v-if="m.pending && s.streaming.value" class="bubble assistant markdown-body streaming" v-html="renderMarkdown(s.streaming.value)" />
            <AgentDeliveredFiles :key="sessionId" :session-id="sessionId" :files="m.files" />
          </template>

          <div v-else-if="m.kind === 'team-notice'" class="team-receipt"><header><strong>{{ m.title }}</strong><span>{{ m.state }}</span></header><details v-if="m.text"><summary>查看子任务回执</summary><p>{{ m.text }}</p></details><small>子任务记录可在上方‘后台子任务’只读展开，输入始终留在当前主对话。</small></div>
          <QuestionRequest v-else-if="m.kind === 'question'" :group="m.group" :draft="questionDraft(m.group)" :error="questionError(m.group)" />
          <details v-else-if="m.historical" class="historical-error">
            <summary>历史错误<span v-if="m.when"> · {{ m.when }}</span><span class="history-action">展开详情</span></summary>
            <div class="bubble error">{{ m.text }}</div>
          </details>
          <template v-else>
            <div class="tag current-error">本次请求错误<span v-if="m.when"> · {{ m.when }}</span></div>
            <div class="bubble error">{{ m.text }}</div>
          </template>
        </div>

        <!-- 打字机缓冲：delta 不落轨迹，只能实时显示 -->
        <template v-if="s.streaming.value">
          <div v-if="!streamingInDelivery" class="bubble assistant markdown-body streaming" v-html="renderMarkdown(s.streaming.value)" />
        </template>
        <div v-else-if="s.busy.value && !pendingQuestions.length" class="muted thinking" role="status">{{ modelStatus.label }}…</div>
      </div>

      <div v-if="pendingQuestions.length" class="question-requests" aria-label="待回答问题">
        <div class="questions-heading" role="status"><strong>{{ pendingQuestions.length > 1 ? `${pendingQuestions.length} 组问题等待你回答` : '请回答下方问题后继续' }}</strong><button class="ghost" @click="s.refreshQuestions?.()">刷新问题</button></div>
        <QuestionRequest v-for="group in pendingQuestions" :key="questionKey(group)" :group="group" :draft="questionDraft(group)" :submitting="s.questionSubmitting?.value === (group.id || group.question_id)" :error="questionError(group)" @update:draft="saveQuestionDraft(group, $event)" @answer="answerQuestion(group, $event)" @dismiss="dismissQuestion(group)" />
      </div>
      <ApprovalRequest v-if="s.approval.value" :approval="s.approval.value" :submitting="!!s.approvalSubmitting.value" :readonly="approvalReadonly" @decide="s.decide" />
      </div>

      <div v-if="modelStatus.banner" class="banner" role="alert"><span>{{ modelStatus.banner }}</span><button class="ghost" aria-label="收起错误提示" title="收起当前提示，失败记录仍保留" @click="s.dismissBanner()"><UiIcon name="close" :size="14" /></button></div>
      <div v-for="notice in questionNotices" :key="notice.key" class="question-error-notice" role="alert"><strong>回答未送达</strong><span>{{ notice.group.questions?.[0]?.question }}</span><p>{{ notice.text }}</p></div>
      <div v-if="questionStateError" class="question-error-notice" role="alert">{{ questionStateError }}<button class="ghost" @click="s.refreshQuestions?.()">重新核对问题</button></div>
      <div v-if="s.approvalError?.value" class="question-error-notice" role="alert">{{ s.approvalError.value }}<button class="ghost" @click="refreshApprovals">重新核对审批</button></div>

      <div v-show="!s.approval.value && !pendingQuestions.length" class="composer">
        <div v-if="fileContext" class="code-actions"><button :disabled="s.busy.value" @click="prepareAction('explain')">解释代码</button><button :disabled="s.busy.value" @click="prepareAction('modify')">提出修改</button><button :disabled="s.busy.value" @click="prepareAction('tests')">生成测试</button><span v-if="selectionText" class="muted">已选中代码</span></div>
        <div v-if="fileContext" class="ctx">
          <label class="ctx-label">
            <input v-model="includeContext" type="checkbox" />
            <span class="mono">
              {{ codeContext?.path || fileContext.path }}:{{ codeContext?.start || fileContext.start_line || 1 }}-{{ codeContext?.end || fileContext.end_line || fileContext.start_line || 1 }}
            </span>
          </label>
          <span v-if="codeContext?.symbol_id" class="muted ctx-sym mono" :title="codeContext.symbol_id">
            {{ String(codeContext.symbol_id).split('#').pop() }}
          </span>
          <button class="ghost" @click="emit('clear-context')">清除</button>
        </div>
        <div v-if="webFeedback || s.webError.value" class="web-feedback" role="status" aria-live="polite">
          <span>{{ webFeedbackText }}</span>
          <div class="web-feedback-actions">
            <button type="button" class="ghost" :disabled="s.webLoading.value || s.webPending.value" @click="recheckWeb">{{ s.webLoading.value ? '检测中…' : '重新检测' }}</button>
            <button v-if="!webAvailable" type="button" class="ghost" @click="emit('open-settings', 'models')">模型设置</button>
            <button type="button" class="ghost" aria-label="收起联网提示" @click="webFeedback = false; s.webError.value = ''">收起</button>
          </div>
        </div>
        <div class="compose-field">
          <ul v-if="pendingAttachments.length" class="composer-attachments" aria-label="待发送附件">
            <li v-for="item in pendingAttachments" :key="item.id" class="attachment-chip" :title="item.file.name">
              <img v-if="item.preview" :src="item.preview" alt="" />
              <UiIcon v-else name="file" :size="14" />
              <span>{{ item.file.name }}</span>
              <button type="button" class="attachment-action" :aria-label="`移除 ${item.file.name}`" :disabled="uploadingAttachments" @click="attachments.remove(item.id)"><UiIcon name="close" :size="13" /></button>
            </li>
          </ul>
          <textarea
            ref="codeComposer"
            v-model="input"
            rows="3"
            aria-label="向代码助手发送消息"
            placeholder="提问或粘贴图片、文件…"
            :title="`${sendHint} · 支持粘贴图片或文件`"
            @keydown="onComposerKeydown"
            @paste="attachments.paste"
            @compositionstart="composing = true"
            @compositionend="composing = false"
          />
          <small v-if="uploadingAttachments" role="status" class="muted">正在上传附件…</small>
          <small v-else-if="attachmentError" role="status" class="attachment-error">{{ attachmentError }}</small>
          <small v-if="draftStorageError" role="status" class="muted">{{ draftStorageError }}</small>
          <small v-if="modelChangeNotice" role="status" class="muted">{{ modelChangeNotice }}</small>
          <div class="send-row">
            <input ref="filePicker" type="file" multiple hidden @change="pickAttachments" />
            <button type="button" class="attachment-action add-attachment" aria-label="添加附件" title="添加附件，也可在输入框粘贴图片或文件" :disabled="!sessionId || uploadingAttachments" @click="filePicker?.click()"><UiIcon name="plus" :size="15" /></button>
            <!-- 联网状态随当前轮消息发送。 -->
            <button
              class="web-toggle"
              :class="{ on: s.web.value, off: !webAvailable }"
              :disabled="s.webPending.value"
              role="switch"
              :aria-checked="s.web.value"
              :aria-busy="s.webPending.value"
              :title="webTitle"
              @click="toggleWeb"
            >
              <span class="web-dot" aria-hidden="true" />
              {{ s.webPending.value ? '检测中…' : !s.web.value ? '联网关闭' : s.webInfo.value?.search_mode === 'builtin' ? '内置联网' : '联网已开' }}
            </button>
            <ModelSelector ref="modelSelector" :session-id="sessionId" :observed-model="s.modelName.value" :visible="visible && !s.approval.value && !pendingQuestions.length" @open-settings="emit('open-settings', $event)" @selected="modelSelected" />
            <button class="primary" :disabled="!canSend" :title="sendHint" @click="send"><UiIcon name="arrow-up" :size="13" />发送</button>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.ai { display: flex; flex: 1; flex-direction: column; min-width: 0; min-height: 0; height: 100%; background: var(--panel); }
.ai-meta { flex: none; min-width: 0; min-height: 0; background: var(--ide-chrome, var(--panel-soft)); }
.conversation-body { display: flex; flex: 1 1 0%; flex-direction: column; min-width: 0; min-height: 0; }
.has-questions .ai-meta { flex: 0 1 auto; max-height: 32%; overflow-y: auto; }.has-questions .list { flex: 0 1 26%; min-height: 48px; }.question-requests { flex: 1 1 0%; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: 10px 12px; display: flex; flex-direction: column; gap: 10px; border-top: 1px solid var(--border); }.question-requests > :deep(.question-request) { flex: none; }.questions-heading { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; color: var(--muted); font-size: var(--fs-2xs); }.questions-heading strong { font-weight: var(--fw-medium); }.questions-heading button { margin-left: auto; font-size: var(--fs-2xs); }.has-questions.has-approval .question-requests { flex: 1 1 45%; }.has-questions.has-approval .conversation-body > :deep(.approval-request) { flex: 1 1 40%; }.has-questions.has-approval .list { flex: 0 1 10%; min-height: 0; }
.has-approval .ai-meta { flex: 0 1 auto; max-height: 40%; overflow-y: auto; overscroll-behavior: contain; }
.has-approval .conversation-body { padding: 8px; gap: 8px; }
.has-approval .list { flex: 0 1 20%; max-height: 20%; padding: 4px 8px; }
.has-approval .conversation-body > :deep(.approval-request) { flex: 1 1 0%; min-height: 0; max-height: none; max-width: none; }
.has-approval .banner { flex: 0 1 auto; min-height: 0; max-height: 15%; overflow: auto; }
.ai-meta .review-entry { flex: none; border-color: transparent; background: transparent; color: var(--text-2); font-size: inherit; white-space: nowrap; }
.ai-meta .review-entry:hover { color: var(--text); background: var(--hover); }
.team-receipt { border: 1px solid var(--border); border-radius: 6px; background: var(--panel-soft); padding: 9px; font-size: var(--fs-xs); }.team-receipt header { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; color: var(--muted); }.team-receipt header strong { color: var(--text); }.team-receipt header button { margin-left: auto; color: var(--accent); font-size: var(--fs-2xs); }.team-receipt summary { margin-top: 6px; cursor: pointer; color: var(--accent); }.team-receipt p { margin: 7px 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.7; }.team-receipt small { display: block; margin-top: 6px; color: var(--muted); font-size: var(--fs-2xs); }
.assistant-header { display: flex; align-items: center; gap: 6px; min-height: 36px; padding: 4px 12px; border-bottom: 1px solid var(--ide-divider, var(--border)); font-size: var(--fs-sm); }
.assistant-icon { color: var(--muted); }
.title { color: var(--text); font-weight: var(--fw-semibold); white-space: nowrap; }
.chip { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fs-2xs); padding: 2px 6px; border-radius: 4px; color: var(--muted); background: var(--panel-soft); }
.connection-status { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 1px 8px; min-width: 0; margin-left: auto; font-size: var(--fs-2xs); line-height: var(--lh-tight); color: var(--muted); }
.connection-status > span { white-space: nowrap; }
.connection-status .closed, .connection-status .error { color: var(--err); }
.connection-status .busy { color: var(--accent); }
.connection-status .incomplete { color: var(--warn); }
.connection-label { display: inline-flex; align-items: center; gap: 4px; }
.dot { width: 5px; height: 5px; border-radius: 50%; background: var(--muted); flex: none; }
.connection-label.open .dot { background: var(--ok); }
.connection-label.closed .dot { background: var(--err); }
.assistant-header button { flex: none; font-size: var(--fs-2xs); }
.ghost { min-height: 24px; border: none; background: transparent; color: var(--muted); padding: 2px 5px; }.ghost:hover { background: var(--hover); color: var(--text); }.danger-text { color: var(--err); }
.danger-text:hover { background: var(--err-soft); color: var(--err); }
.ai-meta :deep(.background-agent-tasks) { padding-block: 2px; border-bottom-color: var(--ide-divider, var(--border)); }
.ai-meta :deep(.background-visualization) { gap: 2px; }
.ai-meta :deep(.monitor-trigger), .ai-meta :deep(.trace-window-trigger) { color: var(--text-2); background: transparent; border-color: transparent; }
.ai-meta :deep(.monitor-trigger:hover:not(:disabled)), .ai-meta :deep(.trace-window-trigger:hover:not(:disabled)) { color: var(--text); background: var(--hover); }
.list { flex: 1; min-height: 0; overflow-y: auto; padding: 15px 12px; display: flex; flex-direction: column; gap: 16px; scroll-behavior: auto; }
.archived-question-history { flex: none; border: 1px solid var(--border); border-radius: 6px; background: var(--panel-soft); font-size: var(--fs-2xs); color: var(--muted); }
.archived-question-history > summary { padding: 8px 10px; cursor: pointer; }
.archived-question-items { display: flex; flex-direction: column; gap: 8px; padding: 0 10px 10px; max-height: 300px; overflow-y: auto; overscroll-behavior: contain; }
.empty { display: flex; flex-direction: column; gap: 7px; padding: 10px 4px; font-size: var(--fs-sm); line-height: var(--lh-relaxed); }
.empty > strong { color: var(--text); font-weight: var(--fw-semibold); }
.empty p { margin: 0; overflow-wrap: anywhere; }
.empty-sub { color: var(--muted); font-size: var(--fs-xs); }
.no-session { align-items: center; text-align: center; max-width: 300px; margin: auto; padding: 24px; }
.no-session p { font-size: var(--fs-xs); }
.welcome-icon { color: var(--muted); }
.msg { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.internal-message { color: var(--muted); font-size: var(--fs-xs); min-width: 0; }
.internal-message summary { cursor: pointer; line-height: 1.7; }
.internal-message pre { margin: 8px 0 0; padding: 10px; background: var(--panel-soft); border-radius: 6px; white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; line-height: 1.7; max-height: 240px; overflow-y: auto; }
.bubble { min-width: 0; padding: 11px 13px; border-radius: 9px; font-size: var(--fs-sm); white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; line-height: 1.85; }
.bubble.user { background: var(--accent-soft); align-self: flex-end; max-width: 94%; color: var(--text); border: 1px solid color-mix(in srgb, var(--accent) 10%, transparent); }
.bubble.assistant { background: transparent; padding: 0 1px; color: var(--text-2); }
.markdown-body { white-space: normal; }
.markdown-body :deep(> :first-child) { margin-top: 0; }.markdown-body :deep(> :last-child) { margin-bottom: 0; }
.markdown-body :deep(p) { margin: 0 0 12px; }.markdown-body :deep(h1), .markdown-body :deep(h2), .markdown-body :deep(h3), .markdown-body :deep(h4), .markdown-body :deep(h5), .markdown-body :deep(h6) { color: var(--text); font-size: var(--fs-sm); font-weight: var(--fw-semibold); line-height: 1.65; margin: 20px 0 9px; }
.markdown-body :deep(h1), .markdown-body :deep(h2) { font-size: var(--fs-lg); }.markdown-body :deep(strong) { color: var(--text); font-weight: var(--fw-semibold); }
.markdown-body :deep(ul), .markdown-body :deep(ol) { padding-left: 22px; margin: 8px 0 14px; }.markdown-body :deep(li) { margin: 4px 0; }.markdown-body :deep(li > p) { margin-bottom: 5px; }
.markdown-body :deep(a) { color: var(--accent); text-decoration: underline; text-underline-offset: 3px; overflow-wrap: anywhere; }
.markdown-body :deep(code) { padding: 2px 4px; border-radius: 4px; background: var(--panel-soft); color: var(--text); font: var(--fs-xs)/1.7 var(--font-mono, monospace); }
.markdown-body :deep(pre) { margin: 12px 0; width: 100%; min-width: 0; max-width: 100%; padding: 12px; background: var(--panel-soft); border: 1px solid var(--border); border-radius: 6px; white-space: pre-wrap; overflow-wrap: anywhere; word-break: normal; overflow: auto; line-height: 1.7; }
.markdown-body :deep(pre code) { display: block; min-width: 0; max-width: 100%; padding: 0; white-space: inherit; overflow-wrap: inherit; word-break: inherit; background: transparent; }
.markdown-body :deep(blockquote) { margin: 12px 0; padding: 4px 12px; border-left: 3px solid var(--accent-border); color: var(--muted); }.markdown-body :deep(blockquote p:last-child) { margin-bottom: 0; }
.markdown-body :deep(table) { display: block; width: max-content; max-width: 100%; border-collapse: collapse; margin: 12px 0; overflow-x: auto; font-size: var(--fs-xs); }.markdown-body :deep(th), .markdown-body :deep(td) { padding: 7px 10px; border: 1px solid var(--border); text-align: left; }.markdown-body :deep(th) { color: var(--text); background: var(--panel-soft); font-weight: var(--fw-semibold); }.markdown-body :deep(hr) { margin: 18px 0; border: 0; border-top: 1px solid var(--border); }
.bubble.error { background: var(--err-soft); color: var(--err); font-size: var(--fs-xs); line-height: 1.7; border-left: 2px solid var(--err); border-radius: 0 6px 6px 0; }
.current-error { color: var(--err); }.historical-error { border: 1px solid var(--border); background: var(--panel-soft); border-radius: 6px; font-size: var(--fs-2xs); color: var(--muted); }
.historical-error summary { cursor: pointer; padding: 9px 10px; line-height: 1.7; }.historical-error summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }.historical-error .history-action { float: right; margin-left: 8px; }.historical-error[open] .history-action { display: none; }.historical-error .bubble { margin: 0 8px 8px; }
.bubble.streaming { opacity: .85; }.tag { font-size: var(--fs-2xs); color: var(--muted); }.tag.warn { color: var(--warn); }.thinking { font-size: var(--fs-xs); padding: 3px 0; }
.history-load-error { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: var(--fs-xs); color: var(--err); overflow-wrap: anywhere; }
.tool { border: 1px solid var(--border); border-radius: 6px; overflow: hidden; background: var(--panel); }
.tool > :deep(.tool-explanation) { border-top: 0; border-bottom: 1px solid var(--border); }
.tool-pending-explanation { margin: 0; padding: 8px 11px; color: var(--muted); font-size: var(--fs-2xs); line-height: 1.6; }
.tool-head { width: 100%; display: flex; align-items: center; gap: 6px; min-height: 33px; padding: 7px 9px; border: 0; border-radius: 0; text-align: left; cursor: pointer; font-size: var(--fs-2xs); background: var(--panel-soft); }
.tool-head:hover { background: var(--hover); }.caret { color: var(--muted); transition: transform .12s; }.caret.open { transform: rotate(90deg); }.tool-name { font-weight: var(--fw-medium); flex: none; }.tool-args { min-width: 0; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.tool-state { margin-left: auto; flex: none; font-size: var(--fs-2xs); color: var(--muted); }.tool-state.ok { color: var(--ok); }.tool-state.denied { color: var(--warn); }.tool-state.error { color: var(--err); }
.tool-head:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.tool-details { border-top: 1px solid var(--border); padding: 10px 12px; display: grid; gap: 11px; min-width: 0; }.tool-section { min-width: 0; }.tool-section > strong { display: block; margin-bottom: 5px; font-size: var(--fs-2xs); color: var(--text); font-weight: var(--fw-medium); }
.tool-result, .tool-parameters { margin: 0; padding: 9px 10px; font-size: var(--fs-xs); background: var(--panel-soft); max-height: 220px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; border: 1px solid var(--border); border-radius: 4px; }
.review-link { display: block; width: 100%; min-height: 30px; border: 0; border-radius: 0; font-size: var(--fs-xs); background: var(--accent-soft); color: var(--accent); text-align: left; padding: 6px 10px; }
.approval { flex: none; border-top: 1px solid var(--border); padding: 14px; background: var(--warn-soft); }.approval-title { font-size: var(--fs-sm); font-weight: var(--fw-semibold); color: var(--warn); margin-bottom: 8px; }.approval-args { font-size: var(--fs-xs); max-height: 90px; overflow: auto; white-space: pre-wrap; margin-bottom: 10px; }.approval-actions { display: flex; gap: 8px; }
.banner { display: flex; align-items: flex-start; gap: 8px; flex: none; margin: 0 12px 10px; padding: 9px 11px; border-radius: 6px; font-size: var(--fs-xs); background: var(--err-soft); color: var(--err); overflow-wrap: anywhere; }.banner > span { flex: 1; min-width: 0; }.banner > button { flex: none; color: inherit; }
.question-error-notice { flex: 0 1 auto; min-height: 0; max-height: 15%; overflow: auto; margin: 0 12px 8px; padding: 8px 10px; border-radius: 6px; background: var(--err-soft); color: var(--err); font-size: var(--fs-2xs); line-height: 1.7; overflow-wrap: anywhere; }.question-error-notice strong { margin-right: 7px; }.question-error-notice p { margin: 5px 0 0; }.question-error-notice button { margin-left: 6px; }
.composer { flex: none; display: grid; gap: 4px; min-width: 0; border-top: 1px solid var(--ide-divider, var(--border)); background: var(--ide-chrome, var(--panel-soft)); padding: 6px 10px 9px; }
.code-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 2px; }
.code-actions button { min-height: 25px; padding: 3px 6px; background: transparent; border: 1px solid transparent; border-radius: 4px; color: var(--text-2); font-size: var(--fs-2xs); }
.code-actions button:hover:not(:disabled) { color: var(--text); background: var(--hover); }
.code-actions > span { margin-left: 4px; font-size: var(--fs-2xs); }
.ctx { display: flex; align-items: center; gap: 7px; min-width: 0; padding: 0 4px; color: var(--text-2); font-size: var(--fs-2xs); }
.ctx-label { display: flex; align-items: center; gap: 6px; min-width: 0; cursor: pointer; }.ctx-label span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.ctx-label input { flex: none; margin: 0; accent-color: var(--accent); }.ctx-sym { font-size: var(--fs-2xs); max-width: 90px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.ctx .ghost { margin-left: auto; font-size: var(--fs-2xs); flex: none; }
.compose-field { min-width: 0; border: 1px solid var(--border-strong); border-radius: 7px; background: var(--panel); }
.compose-field:has(textarea:focus) { border-color: var(--accent); box-shadow: var(--focus-ring); }
.compose-field textarea { display: block; width: 100%; min-height: 69px; max-height: 35vh; resize: vertical; padding: 8px 10px; border: 0; border-radius: 7px 7px 0 0; font-size: var(--fs-sm); line-height: var(--lh-normal); background: transparent; }
.compose-field textarea:focus { box-shadow: none; }
.compose-field > small { display: block; padding: 0 9px 4px; font-size: var(--fs-2xs); overflow-wrap: anywhere; }
.composer-attachments, .message-attachments { display: flex; flex-wrap: wrap; gap: 5px; min-width: 0; margin: 0; list-style: none; }
.composer-attachments { padding: 7px 8px 0; max-height: 108px; overflow-y: auto; }
.message-attachments { padding: 3px 0 0; }
.attachment-chip, .message-attachments li { display: inline-flex; align-items: center; gap: 5px; min-width: 0; max-width: 100%; padding: 2px 5px; border: 1px solid var(--border); border-radius: 5px; background: var(--panel-soft); color: var(--text-2); font-size: var(--fs-2xs); }
.attachment-chip > span, .message-attachments li > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.attachment-chip img { width: 26px; height: 26px; object-fit: cover; border-radius: 3px; }
.attachment-chip svg, .attachment-chip img, .message-attachments svg { flex: none; }
.attachment-action { display: inline-grid; flex: none; place-items: center; min-width: 24px; min-height: 24px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: var(--text-2); }
.attachment-action:hover:not(:disabled) { background: var(--hover); color: var(--text); }
.attachment-action:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.attachment-error { color: var(--err); }
.send-row { display: grid; grid-template-columns: auto auto minmax(0, 1fr) auto; align-items: center; gap: 4px; padding: 4px 5px; border-top: 1px solid var(--ide-divider, var(--border)); }
.send-row :deep(.model-trigger) { gap: 4px; padding-inline: 5px; }
.send-row .primary { display: inline-flex; align-items: center; gap: 4px; min-height: 28px; padding: 3px 8px; border-radius: 5px; font-size: var(--fs-xs); white-space: nowrap; }
.web-toggle { display: inline-flex; align-items: center; flex: none; gap: 5px; min-height: 27px; font-size: var(--fs-2xs); padding: 3px 7px; border-radius: 5px; border: 1px solid transparent; background: transparent; color: var(--muted); cursor: pointer; }.web-toggle .web-dot { width: 5px; height: 5px; border-radius: 50%; background: var(--border-strong); flex: none; }.web-toggle.on { color: var(--accent); background: var(--accent-soft); }.web-toggle.on .web-dot { background: var(--accent); }.web-toggle.off { cursor: pointer; }.web-toggle:disabled { cursor: wait; opacity: .6; }.web-toggle:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }.tiny { font-size: var(--fs-2xs); }
.web-toggle { white-space: nowrap; }
@media (max-width: 440px) { .ctx-sym { display: none; } }
@media (max-height: 600px) { .has-approval .list { display: none; }.has-approval .conversation-body { padding: 6px; } }
.web-feedback { display: grid; gap: 5px; min-width: 0; border: 1px solid var(--border); border-radius: 6px; background: var(--panel-soft); padding: 8px 10px; color: var(--muted); font-size: var(--fs-2xs); line-height: 1.6; overflow-wrap: anywhere; }
.web-feedback-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }.web-feedback-actions button { min-height: 28px; padding: 3px 6px; color: var(--accent); }.web-feedback-actions button:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
@media (prefers-reduced-motion: reduce) { .caret { transition: none; } }
</style>
