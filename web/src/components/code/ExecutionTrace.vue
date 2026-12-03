<script setup>
import { computed, nextTick, ref, useId, watch } from 'vue'
import ToolExplanation from '../ToolExplanation.vue'
import UiIcon from '../ui/UiIcon.vue'
import { executionTraceTimeline, filterExecutionTrace, projectExecutionTrace, traceDuration } from '../../lib/executionTrace.js'
import { renderMarkdown } from '../../lib/markdown.js'

const props = defineProps({ events: { type: Array, default: () => [] }, busy: Boolean, loading: Boolean,
  error: { type: String, default: '' } })
const emit = defineEmits(['retry'])
const uid = useId(), mode = ref('calls'), query = ref(''), page = ref(0), selected = ref(null), focused = ref(null), opened = ref(new Set())
const timelineScroll = ref(null)
const modes = [{ id: 'duration', label: '时长' }, { id: 'calls', label: '调用' }]
const lanes = [{ id: 0, label: '输入' }, { id: 1, label: '模型' }, { id: 2, label: '工具' }]
const pageSize = 60, rowElements = new Map(), spanElements = new Map()
const timelineSlotWidth = 24
const turnMarkerWidth = 52
const trace = computed(() => projectExecutionTrace(props.events, { busy: props.busy }))
const matching = computed(() => filterExecutionTrace(trace.value.rows, query.value))
const pages = computed(() => Math.max(1, Math.ceil(matching.value.length / pageSize)))
const shown = computed(() => matching.value.slice(page.value * pageSize, (page.value + 1) * pageSize))
const timeline = computed(() => executionTraceTimeline(matching.value, mode.value))
const spans = computed(() => timeline.value?.spans || [])
const sourceRows = computed(() => new Map(trace.value.rows.map(row => [row.index, row])))
const turnMarkers = computed(() => mode.value === 'calls' ? spans.value.filter(span => span.kind === 'input') : [])
const timelineWidth = computed(() => {
  const slotWidth = turnMarkers.value.reduce((width, span, index, markers) => index === 0
    ? width : Math.max(width, turnMarkerWidth / (span.start - markers[index - 1].start)), timelineSlotWidth)
  return spans.value.length * slotWidth
})
const timelineRange = computed(() => Math.max(1, (timeline.value?.end ?? 0) - (timeline.value?.start ?? 0)))
const overviewNote = computed(() => mode.value === 'duration'
  ? `模型耗时仅取已记录的请求计时；工具区间包含审批和排队。${trace.value.missingTimings ? ` ${trace.value.missingTimings} 条调用未记录完整耗时。` : ''}`
  : '每条记录等宽，按发生顺序排列。轮次标记与用户输入对齐。')
const firstFocus = computed(() => spans.value.some(span => span.index === focused.value) ? focused.value : spans.value[0]?.index)
function role(row) { return ({ input: '输入', assistant: '助手', tool: '工具', error: '错误', done: '结束' })[row.kind] || '记录' }
function turnLabel(turn) { return turn > 0 ? `第 ${turn} 轮` : '前序记录' }
function rowTitle(row) { return `${turnLabel(row.turn)} · #${row.seq} · ${role(row)} · ${row.name || row.text.slice(0, 70)}${row.status ? ` · ${row.status}` : ''}` }
function timelinePosition(start) { return `${(start - timeline.value.start) / timelineRange.value * 100}%` }
function blockStyle(span) {
  const extent = `${(span.end - span.start) / timelineRange.value * 100}%`
  return { left: timelinePosition(span.start),
    width: mode.value === 'duration' ? `max(4px, ${extent})` : `max(4px, ${extent} - 3px)` }
}
function remember(map, key, element) { if (element) map.set(key, element); else map.delete(key) }
function revealSpan(index) {
  const scroller = timelineScroll.value, element = spanElements.get(index)
  if (!scroller || !element) return
  const viewport = scroller.getBoundingClientRect(), bar = element.getBoundingClientRect()
  if (bar.left < viewport.left + 4) scroller.scrollLeft += bar.left - viewport.left - 4
  else if (bar.right > viewport.right - 4) scroller.scrollLeft += bar.right - viewport.right + 4
}
async function locate(index) {
  const target = matching.value.findIndex(row => row.index === index)
  if (target < 0) return
  selected.value = index; focused.value = index; page.value = Math.floor(target / pageSize)
  await nextTick()
  rowElements.get(index)?.scrollIntoView({ block: 'nearest', behavior: 'auto' })
  rowElements.get(index)?.focus({ preventScroll: true })
}
async function moveOverview(event, index) {
  const position = spans.value.findIndex(span => span.index === index)
  let next
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') next = Math.min(spans.value.length - 1, Math.max(0, position + (event.key === 'ArrowLeft' ? -1 : 1)))
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = spans.value.length - 1
  else return
  event.preventDefault(); focused.value = spans.value[next].index
  await nextTick()
  spanElements.get(focused.value)?.focus({ preventScroll: true })
  revealSpan(focused.value)
}
function changePage(delta) { page.value = Math.max(0, Math.min(pages.value - 1, page.value + delta)) }
function toggleRow(index, event) {
  const open = Boolean(event.target.open)
  if (opened.value.has(index) === open) return
  const next = new Set(opened.value)
  if (open) next.add(index); else next.delete(index)
  opened.value = next
}
function fullArgs(row) { return JSON.stringify(row.args || {}, null, 2) }
function argsPreview(row) { return JSON.stringify(row.args || {}).slice(0, 180) }
watch(query, () => {
  page.value = 0; selected.value = focused.value = null
  if (timelineScroll.value) timelineScroll.value.scrollLeft = 0
})
watch(mode, async () => { await nextTick(); revealSpan(selected.value ?? focused.value) })
watch(pages, count => { page.value = Math.min(page.value, count - 1) })
watch(() => props.events, () => { rowElements.clear(); spanElements.clear() })
</script>

<template>
  <section class="execution-trace" :aria-labelledby="`${uid}-title`" :aria-busy="loading">
    <h3 :id="`${uid}-title`" class="sr-only">当前对话执行轨迹</h3>
    <div class="trace-toolbar">
      <div class="trace-modes" role="group" aria-label="轨迹概览方式">
        <button v-for="item in modes" :key="item.id" type="button" :aria-pressed="mode === item.id" @click="mode = item.id">{{ item.label }}</button>
      </div>
      <label class="trace-search"><UiIcon name="search" :size="14" /><span class="sr-only">搜索公开执行记录</span><input v-model="query" type="search" placeholder="搜索工具、说明或结果" /></label>
    </div>
    <div class="trace-summary" role="status"><span>{{ trace.turns }} 轮</span><span>{{ trace.tools }} 次工具调用</span><span v-if="trace.errors" class="trace-failure">{{ trace.errors }} 条失败记录</span><span v-if="busy" class="trace-running">任务进行中</span><span v-else>当前未执行</span><span v-if="query">匹配 {{ matching.length }} 条</span></div>
    <p v-if="error" class="trace-error" role="alert">{{ error }} <button type="button" @click="emit('retry')">重新读取</button></p>
    <p v-if="loading && !trace.rows.length" class="trace-empty" role="status">正在读取执行轨迹…</p>
    <p v-else-if="!trace.rows.length && !error" class="trace-empty">尚无执行记录。任务开始后，公开说明、工具调用和结果会按顺序显示。</p>
    <template v-if="trace.rows.length">
      <div class="trace-overview" :class="{ 'has-turn-markers': turnMarkers.length }">
        <div class="trace-lane-labels" aria-hidden="true"><span v-for="lane in lanes" :key="lane.id" class="lane-label">{{ lane.label }}</span></div>
        <div ref="timelineScroll" class="trace-timeline-scroll" role="region" aria-label="执行轨迹概览" :aria-describedby="`${uid}-timeline-help`" :tabindex="spans.length ? 0 : -1">
          <div class="trace-timeline-stage" :style="{ minWidth: `calc(${timelineWidth}px + var(--trace-timeline-inset) * 2)` }">
            <div v-if="turnMarkers.length" class="trace-turn-markers" aria-hidden="true">
              <span v-for="span in turnMarkers" :key="span.index" class="trace-turn-marker" :data-turn="sourceRows.get(span.index).turn" :style="{ left: timelinePosition(span.start) }">{{ turnLabel(sourceRows.get(span.index).turn) }}</span>
            </div>
            <div v-for="lane in lanes" :key="lane.id" class="lane-track" :class="`lane-${lane.id}`">
              <button v-for="span in spans.filter(item => item.lane === lane.id)" :key="span.index" :ref="element => remember(spanElements, span.index, element)" type="button" class="trace-span" :class="{ 'is-error': span.isError, 'is-selected': selected === span.index }" :style="blockStyle(span)" :tabindex="firstFocus === span.index ? 0 : -1" :title="`${rowTitle(sourceRows.get(span.index))} · ${traceDuration(sourceRows.get(span.index).elapsedMs)}`" :aria-label="`${rowTitle(sourceRows.get(span.index))}，回车定位记录`" @click="locate(span.index)" @focus="focused = span.index" @keydown="moveOverview($event, span.index)" />
            </div>
          </div>
        </div>
      </div>
      <p :id="`${uid}-timeline-help`" class="trace-caption">{{ overviewNote }} <span v-if="spans.length">长轨迹可横向滑动，方向键浏览，回车定位记录。</span></p>
      <p v-if="!matching.length" class="trace-empty" role="status">没有匹配的公开记录。<button type="button" @click="query = ''">清除搜索</button></p>
      <ol v-else class="trace-ledger" aria-label="按发生顺序排列的公开记录">
        <li v-for="row in shown" :key="row.id" :ref="element => remember(rowElements, row.index, element)" tabindex="-1" class="trace-row" :class="[row.kind, { 'is-selected': selected === row.index }]">
          <div class="trace-row-meta"><span class="trace-role">{{ role(row) }}</span><span class="trace-sequence">#{{ row.seq }} · {{ turnLabel(row.turn) }}</span><span v-if="row.status" class="trace-state" :class="row.state">{{ row.status }}</span><span v-if="row.kind === 'tool' || row.kind === 'assistant'" class="trace-duration">{{ traceDuration(row.elapsedMs) }}</span></div>
          <template v-if="row.kind === 'tool'">
            <ToolExplanation :explanation="row.explanation" :expanded="opened.has(row.index)" />
            <details class="trace-tool-details" :open="opened.has(row.index)" @toggle="toggleRow(row.index, $event)">
              <summary><strong class="mono">{{ row.name }}</strong><code>{{ argsPreview(row) }}</code><span class="trace-open-hint">参数与结果</span></summary>
              <div v-if="opened.has(row.index)" class="trace-tool-body"><strong>实际提交参数</strong><pre>{{ fullArgs(row) }}</pre><strong>实际返回结果</strong><pre>{{ row.hasResult ? (row.resultMissing ? '历史记录未保存结果正文' : row.result || '（工具返回空内容）') : row.state === 'running' || row.state === 'waiting' ? '尚未返回结果' : '未记录结果；不能据此认定执行成功' }}</pre><p v-if="!row.dispatched">历史中缺少工具派发记录；无法确认实际开始时间。</p><p v-if="row.elapsedMs !== null">工具区间取派发与结果记录的时间差，包含审批、排队与执行。</p></div>
            </details>
          </template>
          <template v-else>
            <p v-if="row.modelRequest" class="trace-model-label">模型请求 {{ row.step || '' }}<span v-if="row.outputSeq"> · 公开输出 #{{ row.outputSeq }}</span></p>
            <p v-if="row.modelRequest && row.startedAt === null" class="trace-model-label">历史缺少请求开始事件，概览未估算开始位置。</p>
            <div v-if="row.kind === 'assistant' && row.text && !row.onlyTools" class="trace-public-text trace-markdown" v-html="renderMarkdown(row.text)" />
            <p v-else-if="row.text" class="trace-public-text" :class="{ 'only-tools': row.onlyTools }">{{ row.text }}</p>
            <p v-else-if="row.kind === 'done'" class="trace-public-text">本轮执行已结束。</p>
            <p v-if="row.stopReason" class="trace-stop-reason">结束原因：{{ row.stopReason }}</p>
            <p v-if="row.incomplete" class="trace-stop-reason">{{ row.incomplete.label }}</p>
          </template>
        </li>
      </ol>
      <nav v-if="matching.length > pageSize" class="trace-pagination" aria-label="执行记录分页"><button type="button" :disabled="page === 0" @click="changePage(-1)">上一页</button><span>{{ page + 1 }} / {{ pages }} · 共 {{ matching.length }} 条</span><button type="button" :disabled="page + 1 >= pages" @click="changePage(1)">下一页</button></nav>
    </template>
  </section>
</template>

<style scoped>
.execution-trace { --trace-model: #7357a6; display: flex; flex: 1; flex-direction: column; min-height: 0; min-width: 0; width: 100%; height: 100%; color: var(--text); background: var(--panel); font-size: var(--fs-xs); }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
.trace-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 10px 12px 6px; }
.trace-modes { display: flex; gap: 3px; }
.trace-modes button, .trace-pagination button, .trace-error button, .trace-empty button { min-height: 30px; padding: 4px 10px; border: 1px solid var(--border); border-radius: var(--r-sm); background: var(--panel); color: var(--text-2); cursor: pointer; font: inherit; }
.trace-modes button[aria-pressed="true"] { border-color: var(--accent-border); color: var(--accent); background: var(--accent-soft); font-weight: var(--fw-medium); }
.trace-modes button:hover, .trace-pagination button:hover:not(:disabled) { background: var(--hover); }
.trace-search { margin-left: auto; flex: 1; max-width: 260px; min-width: 160px; display: flex; align-items: center; gap: 6px; color: var(--muted); border: 1px solid var(--border); border-radius: var(--r-sm); padding: 4px 8px; }
.trace-search input { width: 100%; min-width: 0; padding: 0; border: 0; outline: none; background: transparent; color: var(--text); font: inherit; line-height: 22px; }
.trace-search:focus-within { outline: 2px solid var(--accent); outline-offset: 2px; }
.trace-summary { display: flex; flex-wrap: wrap; gap: 4px 12px; padding: 2px 12px 8px; color: var(--muted); font-size: var(--fs-2xs); font-variant-numeric: tabular-nums; }
.trace-failure { color: var(--err); }.trace-running { color: var(--accent); }
.trace-overview { --trace-timeline-inset: 8px; --trace-lane-height: 14px; --trace-lane-gap: 5px; flex-shrink: 0; display: grid; grid-template-columns: 42px minmax(0, 1fr); border-block: 1px solid var(--border); background: var(--panel-soft); }
.trace-lane-labels, .trace-timeline-stage { display: grid; grid-auto-rows: var(--trace-lane-height); align-content: start; align-items: center; gap: var(--trace-lane-gap); padding-block: var(--trace-timeline-inset); }
.trace-lane-labels { padding-inline-start: 12px; border-inline-end: 1px solid var(--border); }
.has-turn-markers .trace-lane-labels { padding-block-start: calc(var(--trace-timeline-inset) + var(--trace-lane-height) + var(--trace-lane-gap)); }
.lane-label { color: var(--muted); font-size: 10px; }
.trace-timeline-scroll { min-width: 0; overflow-x: auto; overscroll-behavior-x: contain; }
.trace-timeline-scroll:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.trace-timeline-stage { padding-inline: var(--trace-timeline-inset); }
.trace-turn-markers { position: relative; height: var(--trace-lane-height); pointer-events: none; }
.trace-turn-marker { position: absolute; top: 0; padding-inline: 5px; border-inline-start: 1px solid var(--border-strong); white-space: nowrap; color: var(--text-2); font-size: 10px; line-height: var(--trace-lane-height); }
.lane-track { position: relative; height: 12px; }
.trace-span { position: absolute; top: 0; height: 12px; min-height: 0; min-width: 2px; max-width: 100%; padding: 0; line-height: 0; border: 1px solid var(--panel); border-radius: 2px; background: var(--ok); opacity: .78; cursor: pointer; }
.lane-1 .trace-span { background: var(--trace-model); }.lane-2 .trace-span { background: var(--warn); }.trace-span.is-error { background: var(--err); }.trace-span:hover, .trace-span.is-selected { opacity: 1; outline: 1px solid var(--text); outline-offset: 1px; z-index: 1; }
.trace-caption { flex-shrink: 0; margin: 0; padding: 7px 12px; color: var(--muted); font-size: var(--fs-2xs); line-height: 1.6; }.trace-caption span { white-space: normal; }
.trace-ledger { flex: 1; min-height: 70px; overflow-y: auto; margin: 0; padding: 0; list-style: none; overscroll-behavior: contain; }
.trace-row { min-width: 0; padding: 10px 12px; border-bottom: 1px solid var(--border); scroll-margin: 8px; }.trace-row.is-selected { background: var(--accent-soft); }
.trace-row-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 9px; margin-bottom: 7px; font-size: var(--fs-2xs); }
.trace-role { padding: 1px 6px; color: var(--trace-model); background: var(--panel-soft); border: 1px solid var(--border); border-radius: 3px; }
.input .trace-role { color: var(--ok); }.tool .trace-role { color: var(--warn); }.error .trace-role { color: var(--err); }
.trace-sequence, .trace-duration, .trace-model-label, .trace-stop-reason { color: var(--muted); font-size: var(--fs-2xs); }.trace-duration { margin-left: auto; font-variant-numeric: tabular-nums; }
.trace-state { color: var(--muted); }.trace-state.ok { color: var(--ok); }.trace-state.failed { color: var(--err); }.trace-state.running { color: var(--accent); }.trace-state.waiting { color: var(--warn); }
.trace-row :deep(.tool-explanation) { border: 1px solid var(--border); border-radius: var(--r-sm); margin-bottom: 7px; padding: 6px 9px; }
.trace-tool-details summary { display: flex; align-items: baseline; flex-wrap: wrap; gap: 6px; cursor: pointer; list-style: none; min-height: 26px; }.trace-tool-details summary::before { content: '▸'; color: var(--muted); }.trace-tool-details[open] summary::before { content: '▾'; }
.trace-tool-details summary strong { flex-shrink: 0; font-size: var(--fs-xs); }.trace-tool-details summary code { flex: 1; min-width: 50px; max-width: 100%; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: var(--fs-2xs); color: var(--muted); }
.trace-open-hint { color: var(--muted); font-size: var(--fs-2xs); }.trace-tool-body { padding: 8px 0 0; }.trace-tool-body strong { font-weight: var(--fw-medium); font-size: var(--fs-2xs); }
.trace-tool-body pre { margin: 5px 0 12px; padding: 9px; max-height: 320px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; background: var(--panel-soft); border: 1px solid var(--border); border-radius: var(--r-sm); font-size: var(--fs-2xs); line-height: 1.6; }.trace-tool-body p { color: var(--muted); font-size: var(--fs-2xs); }
.trace-model-label { margin: 0 0 5px; }.trace-public-text { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.75; }.trace-public-text.only-tools { color: var(--muted); }.trace-stop-reason { margin: 5px 0 0; }
.trace-markdown { min-width: 0; white-space: normal; }
.trace-markdown :deep(> :first-child) { margin-top: 0; }
.trace-markdown :deep(> :last-child) { margin-bottom: 0; }
.trace-markdown :deep(p), .trace-markdown :deep(ul), .trace-markdown :deep(ol) { margin: 0 0 8px; }
.trace-markdown :deep(ul), .trace-markdown :deep(ol) { padding-inline-start: 22px; }
.trace-markdown :deep(li + li) { margin-top: 4px; }
.trace-markdown :deep(li > :last-child) { margin-bottom: 0; }
.trace-markdown :deep(a) { color: var(--accent); text-decoration: underline; }
.trace-markdown :deep(code) { background: var(--panel-soft); }
.trace-markdown :deep(pre) { margin: 8px 0; padding: 8px; white-space: pre-wrap; background: var(--panel-soft); border-radius: var(--r-sm); }
.trace-markdown :deep(blockquote) { margin: 8px 0; padding-inline-start: 10px; border-inline-start: 2px solid var(--accent-border); }
.trace-markdown :deep(table) { display: block; max-width: 100%; overflow-x: auto; border-collapse: collapse; }
.trace-markdown :deep(th), .trace-markdown :deep(td) { padding: 4px 8px; border: 1px solid var(--border); text-align: start; }
.trace-error { margin: 7px 12px; padding: 10px; background: var(--err-soft); color: var(--err); border-radius: var(--r-sm); overflow-wrap: anywhere; }.trace-empty { padding: 24px 16px; margin: 0; color: var(--muted); line-height: 1.8; }
.trace-pagination { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 8px 12px; border-top: 1px solid var(--border); color: var(--muted); font-size: var(--fs-2xs); }.trace-pagination button:disabled { opacity: .5; cursor: default; }
button:focus-visible, summary:focus-visible, .trace-row:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
:global([data-theme="dark"]) .execution-trace { --trace-model: #c3a7ed; }
@media (max-width: 420px) { .trace-toolbar { align-items: stretch; }.trace-search { flex-basis: 100%; margin-left: 0; max-width: none; }.trace-duration { margin-left: 0; }.trace-tool-details summary code { flex-basis: calc(100% - 24px); }.trace-open-hint { padding-left: 14px; }.trace-row { padding-inline: 10px; } }
</style>
