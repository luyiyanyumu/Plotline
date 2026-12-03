<script setup>
import { computed } from 'vue'

const props = defineProps({
  explanation: { type: Object, default: null },
  expanded: { type: Boolean, default: false },
})
// Only public explanation fields belong here. The server labels any automatic
// supplement; model thinking/reasoning is never a fallback for missing fields.
function publicText(value) {
  if (typeof value === 'string') return value.trim()
  if (Array.isArray(value)) return value.filter(item => typeof item === 'string').map(item => item.trim()).filter(Boolean).join('\n')
  return ''
}
const purpose = computed(() => publicText(props.explanation?.purpose))
const basis = computed(() => publicText(props.explanation?.basis))
const effects = computed(() => publicText(props.explanation?.effects))
const provided = computed(() => !!(purpose.value || basis.value || effects.value))
const explanationSource = computed(() => ['system', 'mixed'].includes(props.explanation?.source) ? props.explanation.source : 'agent')
const sourceLabel = computed(() => ({ agent: '智能体说明', system: '系统生成', mixed: '系统补充' })[explanationSource.value])
const explanationNote = computed(() => explanationSource.value === 'system'
  ? '系统说明仅描述所提交的工具与参数；实际执行请核对工具状态和结果。'
  : explanationSource.value === 'mixed'
    ? '系统补充了缺失的操作描述；实际执行请核对工具状态和结果。'
    : '预期影响用于说明计划；实际执行请核对工具状态和结果。')
</script>

<template>
  <div class="tool-explanation" :class="{ 'is-expanded': expanded, missing: !provided }">
    <p v-if="!provided" class="explanation-missing">历史记录未保存执行说明</p>
    <p v-else-if="!expanded" class="explanation-summary"><strong>执行前说明：</strong><small class="explanation-source">{{ sourceLabel }}</small>{{ purpose || '已提供依据或预期影响，展开查看。' }}</p>
    <template v-else>
      <div class="explanation-title"><strong>执行前说明</strong><small>{{ sourceLabel }}</small></div>
      <dl>
        <div><dt>{{ explanationSource === 'system' ? '操作内容' : '调用目的' }}</dt><dd>{{ purpose || '未提供调用目的。' }}</dd></div>
        <div><dt>依据的已知事实</dt><dd>{{ basis || '未提供依据。' }}</dd></div>
        <div><dt>预期影响</dt><dd>{{ effects || '未提供预期影响。' }}</dd></div>
      </dl>
      <p class="explanation-note">{{ explanationNote }}</p>
    </template>
  </div>
</template>

<style scoped>
.tool-explanation { padding: 7px 11px; border-top: 1px solid var(--border); color: var(--text-2); background: var(--panel); font-size: var(--fs-2xs); line-height: 1.65; min-width: 0; }
.explanation-summary, .explanation-missing { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }
.explanation-summary { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
.explanation-summary strong { color: var(--text); font-weight: var(--fw-medium); }
.explanation-source { margin-right: 6px; font-size: inherit; color: var(--muted); }
.explanation-missing { color: var(--muted); }
.is-expanded { padding: 10px 12px; }
.explanation-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 7px; color: var(--text); margin-bottom: 8px; }
.explanation-title strong { font-weight: var(--fw-medium); }.explanation-title small { font-size: inherit; color: var(--muted); }
dl { margin: 0; display: grid; gap: 8px; } dl > div { min-width: 0; } dt { margin: 0 0 2px; color: var(--text); font-weight: var(--fw-medium); } dd { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word; }
.explanation-note { margin: 10px 0 0; color: var(--muted); }
</style>
