<script setup>
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api.js'
import ExecutionSettings from '../components/settings/ExecutionSettings.vue'
import GeneralSettings from '../components/settings/GeneralSettings.vue'
import ToolsView from './ToolsView.vue'
import { usePreferences } from '../lib/preferences.js'
import { SETTINGS_GROUPS, SETTINGS_SECTIONS, WORKSPACE_SHORTCUTS, searchSettings } from '../lib/settingsCatalog.js'
import EmptyState from '../components/ui/EmptyState.vue'
import UiIcon from '../components/ui/UiIcon.vue'

const ModelProviders = defineAsyncComponent(() => import('../components/settings/ModelProviders.vue'))
const MemoryView = defineAsyncComponent(() => import('./MemoryView.vue'))
const KnowledgeView = defineAsyncComponent(() => import('./KnowledgeView.vue'))
const UsageView = defineAsyncComponent(() => import('./UsageView.vue'))
const AutomationsView = defineAsyncComponent(() => import('./AutomationsView.vue'))
const AuditView = defineAsyncComponent(() => import('./AuditView.vue'))
const resourceViews = { memory: MemoryView, knowledge: KnowledgeView, usage: UsageView, automations: AutomationsView, audit: AuditView }
const resourceSections = Object.keys(resourceViews)

const props = defineProps({
  user: { type: Object, default: null },
  visible: { type: Boolean, default: true },
  initialSection: { type: String, default: 'general' },
  initialToolTab: { type: String, default: 'builtin' },
  desktopAvailable: { type: Boolean, default: false },
  desktopState: { type: Object, default: null },
})
const isAdmin = computed(() => props.user?.role === 'admin')
const accountName = computed(() => props.user?.username || '本地账户')
const accountInitial = computed(() => Array.from(accountName.value.trim())[0]?.toLocaleUpperCase() || 'P')
const accountRole = computed(() => isAdmin.value ? '工作区管理员' : props.user?.role === 'user' ? '工作区成员' : '本地工作区')
const emit = defineEmits(['close', 'section-change', 'open-desktop', 'navigate'])
const { preferences, updatePreference, resetPreferences, storageError } = usePreferences()
const sections = SETTINGS_SECTIONS
const groups = SETTINGS_GROUPS
// Personal preferences are direct destinations. Other multi-page groups retain
// their last selected child so returning to configuration never discards a draft.
const sidebarItems = groups.flatMap(group => group.id === 'workspace'
  ? group.sections.map(id => sections.find(section => section.id === id))
  : [group])
const initialSection = sections.some(item => item.id === props.initialSection) ? props.initialSection : groups.find(group => group.id === props.initialSection)?.sections[0] || 'general'
const activeSection = ref(initialSection)
const groupSelections = ref(Object.fromEntries(groups.map(group => [group.id, group.sections.includes(initialSection) ? initialSection : group.sections[0]])))
const extensionsVisited = ref(activeSection.value === 'extensions')
const modelsVisited = ref(activeSection.value === 'models')
const permissionsVisited = ref(activeSection.value === 'permissions')
const windowPanel = ref(null)
const searchInput = ref(null)
const navigation = ref(null)
let previousFocus = null
async function syncWindow() {
  if (props.visible === false) {
    windowPanel.value?.close()
    if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true })
    previousFocus = null
    return
  }
  await nextTick()
  const panel = windowPanel.value
  if (props.visible !== false && panel && !panel.open) {
    previousFocus = globalThis.document?.activeElement
    panel.showModal()
    searchInput.value?.focus({ preventScroll: true })
  }
}
function windowKeyboard(event) {
  // Native dialogs isolate focus. Prevent IDE shortcuts reaching the editor underneath.
  if (event.isComposing) return
  if ((event.ctrlKey || event.metaKey) && ['f', ','].includes(event.key.toLowerCase()) && !event.altKey) {
    event.preventDefault()
    searchInput.value?.focus({ preventScroll: true })
    searchInput.value?.select()
  }
}
function cancelWindow(event) {
  event.preventDefault()
  if (searchQuery.value) {
    searchQuery.value = ''
    searchInput.value?.focus({ preventScroll: true })
  } else emit('close')
}
function searchKeyboard(event) {
  if (event.isComposing) return
  if (event.key === 'Escape' && searchQuery.value) {
    event.preventDefault()
    searchQuery.value = ''
  } else if (event.key === 'ArrowDown' && searchResults.value.length) {
    event.preventDefault()
    contentPane.value?.querySelector('.search-result')?.focus({ preventScroll: true })
  } else if (event.key === 'Enter' && searchResults.value.length) {
    event.preventDefault()
    selectSection(searchResults.value[0].section, searchResults.value[0].anchor)
  }
}
function navigateCategories(event) {
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const items = [...navigation.value.querySelectorAll('[data-settings-nav]')].filter(item => item.getClientRects().length)
  const index = items.indexOf(event.target)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
  items[next]?.focus()
}
watch(() => props.visible, syncWindow, { flush: 'post' })
onMounted(syncWindow)
onBeforeUnmount(() => { windowPanel.value?.close() })
const modelAnchor = ref('')
const modelPanel = ref(null)
// Load resource screens on first visit and keep their instances while settings are open or hidden.
const visitedResources = ref(new Set(resourceSections.includes(activeSection.value) ? [activeSection.value] : []))
const resourcePanels = {}
const resourceReloads = new Set()
const toolsPanel = ref(null)
const searchQuery = ref('')
const contentPane = ref(null)
const preferenceNotice = ref('')
const searchResults = computed(() => searchSettings(searchQuery.value))
const currentSection = computed(() => sections.find(item => item.id === activeSection.value) || sections[0])
const currentGroup = computed(() => groups.find(group => group.sections.includes(activeSection.value)) || groups[0])
function sectionPath(id) {
  const group = groups.find(group => group.sections.includes(id))
  const section = sections.find(section => section.id === id)
  return group?.sections.length > 1 ? `${group.label} / ${section.label}` : section?.label
}
async function selectGroup(id) {
  const group = groups.find(group => group.id === id)
  if (group) await selectSection(groupSelections.value[id] || group.sections[0])
}
const shortcuts = WORKSPACE_SHORTCUTS
const themeOptions = [{ value: 'light', label: '浅色' }, { value: 'dark', label: '深色' }, { value: 'system', label: '跟随系统' }]
const editorPreview = computed(() => `public class Workspace {\n${' '.repeat(preferences.editorTabSize)}// 按你的习惯阅读代码\n${' '.repeat(preferences.editorTabSize)}String message = "Hello, Code-agent";\n}`)

function setPreference(key, value, event) {
  const saved = updatePreference(key, value)
  preferenceNotice.value = saved ? '偏好已保存' : ''
  if (!saved && event?.target) {
    if (event.target.type === 'checkbox') event.target.checked = preferences[key] === true || preferences[key] === 'on'
    else event.target.value = String(preferences[key])
  }
}
function resetSection(keys) {
  preferenceNotice.value = resetPreferences(keys) ? '本组偏好已恢复默认' : ''
}
function refreshResource(panel) {
  if (!panel || resourceReloads.has(panel)) return
  resourceReloads.add(panel)
  nextTick(async () => {
    try {
      if (props.visible !== false && resourcePanels[activeSection.value] === panel) await panel.reload?.()
    } finally { resourceReloads.delete(panel) }
  })
}
async function selectSection(id, anchor = '') {
  if (!sections.some(item => item.id === id)) id = groups.find(group => group.id === id)?.sections[0] || id
  if (!sections.some(item => item.id === id)) return
  // A new async screen owns its first load; refresh only an existing instance.
  const resourcePanel = resourcePanels[id]
  activeSection.value = id
  groupSelections.value[groups.find(group => group.sections.includes(id)).id] = id
  if (id === 'extensions') extensionsVisited.value = true
  if (id === 'models') { modelsVisited.value = true; modelAnchor.value = anchor }
  if (id === 'permissions') permissionsVisited.value = true
  if (id === 'agents') {
    if (!teamConfig.value) void loadAgentTeam()
    if (!teamBudgetConfig.value) void loadAgentTeamBudgets()
  }
  if (resourceSections.includes(id)) visitedResources.value.add(id)
  refreshResource(resourcePanel)
  emit('section-change', id)
  searchQuery.value = ''
  preferenceNotice.value = ''
  await nextTick()
  if (contentPane.value) contentPane.value.scrollTop = 0
  if (id === 'extensions' && anchor.startsWith('extensions-')) {
    toolsPanel.value?.openCategory(anchor.slice('extensions-'.length))
    await nextTick()
  }
  if (id === 'system' && !service.value && !serviceLoading.value) checkService()
  if (anchor) {
    if (id === 'models') { await modelPanel.value?.focusField(anchor); return }
    const target = contentPane.value?.querySelector(`[id="${anchor}"]`)
    target?.scrollIntoView?.({ block: 'center' })
    if (target?.matches?.('input, select, button, [tabindex]')) target.focus({ preventScroll: true })
    else target?.querySelector?.('input, select, button')?.focus({ preventScroll: true })
  }
}
watch(() => props.initialSection, section => {
  if (section !== activeSection.value) selectSection(section)
})
watch(() => props.initialToolTab, tab => selectSection('extensions', `extensions-${tab}`))
watch(() => props.visible, (visible, previous) => {
  if (visible && previous === false) refreshResource(resourcePanels[activeSection.value])
})
const service = ref(null)
const serviceLoading = ref(false)
const serviceError = ref('')
const serviceCheckedAt = ref('')
async function checkService() {
  if (serviceLoading.value) return
  serviceLoading.value = true
  serviceError.value = ''
  try { service.value = await api.health(); serviceCheckedAt.value = new Date().toLocaleTimeString() }
  catch (e) { service.value = null; serviceError.value = e.message }
  finally { serviceLoading.value = false }
}


const teamConfig = ref(null)
const teamForm = ref({ max_depth: 3, max_parallel: 4 })
const teamLoading = ref(false)
const teamSaving = ref(false)
const teamError = ref('')
const teamNotice = ref('')
const teamChanged = computed(() => teamConfig.value && (
  teamForm.value.max_depth !== teamConfig.value.max_depth ||
  teamForm.value.max_parallel !== teamConfig.value.max_parallel
))

async function loadAgentTeam() {
  if (teamLoading.value || teamSaving.value) return
  teamLoading.value = true
  teamError.value = ''
  try {
    teamConfig.value = await api.settings.agentTeam()
    teamForm.value = { ...teamConfig.value }
  } catch (e) {
    teamError.value = e.message
  } finally { teamLoading.value = false }
}

async function saveAgentTeam() {
  if (teamSaving.value || !isAdmin.value || !teamConfig.value) return
  teamError.value = ''
  teamNotice.value = ''
  const limits = [
    ['max_depth', '最大递归深度', 8],
    ['max_parallel', '并行子智能体上限', 16],
  ]
  for (const [field, label, max] of limits) {
    const value = teamForm.value[field]
    if (!Number.isInteger(value) || value < 1 || value > max) {
      teamError.value = `${label}必须是 1 到 ${max} 的整数`
      return
    }
  }
  teamSaving.value = true
  try {
    teamConfig.value = await api.settings.saveAgentTeam({ ...teamForm.value })
    teamForm.value = { ...teamConfig.value }
    teamNotice.value = '协作设置已保存'
  } catch (e) {
    teamError.value = e.message
  } finally { teamSaving.value = false }
}

const teamBudgetConfig = ref(null)
const teamBudgetForm = ref({ task_tokens: 0, task_seconds: 0, team_tokens: 0, team_seconds: 0 })
const teamBudgetLoading = ref(false)
const teamBudgetSaving = ref(false)
const teamBudgetError = ref('')
const teamBudgetNotice = ref('')
const teamBudgetFields = [['task_tokens', '单次执行 Token 上限', 10000000], ['task_seconds', '单次执行时间上限', 86400], ['team_tokens', '团队总 Token 上限', 100000000], ['team_seconds', '团队总时间上限', 604800]]
const teamBudgetChanged = computed(() => teamBudgetConfig.value && teamBudgetFields.some(([field]) => teamBudgetForm.value[field] !== teamBudgetConfig.value[field]))
async function loadAgentTeamBudgets() {
  if (teamBudgetLoading.value || teamBudgetSaving.value) return
  teamBudgetLoading.value = true
  teamBudgetError.value = ''
  try {
    teamBudgetConfig.value = await api.settings.agentTeamBudgets()
    teamBudgetForm.value = { ...teamBudgetConfig.value }
  } catch (e) { teamBudgetError.value = e.message }
  finally { teamBudgetLoading.value = false }
}
async function saveAgentTeamBudgets() {
  if (teamBudgetSaving.value || teamBudgetLoading.value || !isAdmin.value || !teamBudgetConfig.value) return
  teamBudgetError.value = ''
  teamBudgetNotice.value = ''
  for (const [field, label, max] of teamBudgetFields) {
    const value = teamBudgetForm.value[field]
    if (!Number.isSafeInteger(value) || value < 0 || value > max) {
      teamBudgetError.value = `${label}必须是 0 到 ${max.toLocaleString('zh-CN')} 的整数，0 表示不限制`
      return
    }
  }
  teamBudgetSaving.value = true
  try {
    const payload = Object.fromEntries(teamBudgetFields.map(([field]) => [field, teamBudgetForm.value[field]]))
    teamBudgetConfig.value = await api.settings.saveAgentTeamBudgets(payload)
    teamBudgetForm.value = { ...teamBudgetConfig.value }
    teamBudgetNotice.value = '任务预算已保存'
  } catch (e) { teamBudgetError.value = e.message }
  finally { teamBudgetSaving.value = false }
}

onMounted(() => {
  if (activeSection.value === 'agents') { void loadAgentTeam(); void loadAgentTeamBudgets() }
  if (activeSection.value === 'system') void checkService()
})
</script>

<template>
  <Teleport to="body">
  <dialog ref="windowPanel" class="settings-window" aria-label="设置" @cancel="cancelWindow" @keydown.stop="windowKeyboard">
  <div class="settings-page">
    <div class="settings-workspace">
      <aside class="settings-sidebar">
        <div class="settings-account">
          <span class="account-avatar" aria-hidden="true">{{ accountInitial }}</span>
          <div><strong :title="accountName">{{ accountName }}</strong><span>{{ accountRole }}</span></div>
        </div>
        <div class="settings-search">
          <UiIcon name="search" :size="18" />
          <input ref="searchInput" v-model="searchQuery" type="search" aria-label="搜索设置" placeholder="搜索设置…" @keydown="searchKeyboard" />
          <button v-if="searchQuery" class="search-clear" aria-label="清除设置搜索" @click="searchQuery = ''; searchInput?.focus()"><UiIcon name="close" :size="15" /></button>
        </div>
        <label class="settings-mobile-category"><span>设置分类</span><select :value="activeSection" @change="selectSection($event.target.value)"><optgroup v-for="group in groups" :key="group.id" :label="group.label"><option v-for="id in group.sections" :key="id" :value="id">{{ sections.find(section => section.id === id)?.label }}</option></optgroup></select></label>
        <nav ref="navigation" aria-label="设置分类" @keydown="navigateCategories">
          <div v-for="item in sidebarItems" :key="item.id" class="settings-nav-group" :class="{ 'settings-nav-break': item.id === 'activity' }">
            <button class="settings-nav-item" data-settings-nav
              :aria-current="!(item.sections?.length > 1) && activeSection === item.id && !searchQuery.trim() ? 'page' : undefined"
              :aria-expanded="item.sections?.length > 1 ? currentGroup.id === item.id : undefined"
              :aria-controls="item.sections?.length > 1 ? 'settings-group-' + item.id : undefined"
              @click="item.sections ? selectGroup(item.id) : selectSection(item.id)">
              <UiIcon :name="item.icon" :size="18" /><span>{{ item.label }}</span>
              <UiIcon v-if="item.sections?.length > 1" name="chevron-right" class="nav-chevron" :size="13" />
            </button>
            <div v-if="item.sections?.length > 1" v-show="currentGroup.id === item.id" :id="'settings-group-' + item.id" class="settings-nav-children">
              <button v-for="id in item.sections" :key="id" data-settings-nav :aria-current="activeSection === id && !searchQuery.trim() ? 'page' : undefined" @click="selectSection(id)">{{ sections.find(section => section.id === id)?.label }}</button>
            </div>
          </div>
        </nav>
      </aside>
      <header class="settings-header">
        <h2 id="settings-section-title">{{ searchQuery.trim() ? '搜索结果' : currentSection.label }}</h2>
        <button class="settings-close" aria-label="关闭设置" title="关闭设置 (Esc)" @click="emit('close')"><UiIcon name="close" :size="20" /></button>
      </header>
      <section ref="contentPane" class="settings-content" aria-label="设置内容">
        <div class="settings-content-inner">
          <template v-if="searchQuery.trim()">
            <p class="search-summary" role="status">找到 {{ searchResults.length }} 项与「{{ searchQuery.trim() }}」相关的设置</p>
            <div v-if="searchResults.length" class="search-results"><button v-for="item in searchResults" :key="item.section + item.label" class="search-result" @click="selectSection(item.section, item.anchor)"><div><span>{{ sectionPath(item.section) }}</span><strong>{{ item.label }}</strong></div><UiIcon name="chevron-right" :size="16" /></button></div>
            <EmptyState v-else title="没有找到相关设置" description="试试“主题”“模型”“权限”或“字体”。" icon="search" />
          </template>
          <div v-show="!searchQuery.trim()">
            <p v-if="storageError" class="feedback error" role="alert">{{ storageError }}</p>
            <p v-if="preferenceNotice" class="preference-notice" role="status"><UiIcon name="check" :size="14" />{{ preferenceNotice }}</p>
            <div id="settings-active-panel" role="region" aria-labelledby="settings-section-title">
            <section v-show="activeSection === 'general'" aria-label="通用设置">
              <GeneralSettings :preferences="preferences" :desktop-available="desktopAvailable" :desktop-state="desktopState"
                :visible="visible && activeSection === 'general' && !searchQuery.trim()"
                @preference="setPreference" @reset="resetSection" @navigate="selectSection" @open-desktop="emit('open-desktop')" />
            </section>

            <section v-show="activeSection === 'appearance'" aria-label="外观设置">
              <div class="setting-group"><h3>主题与体验</h3>
                <div id="theme" class="theme-setting"><span class="setting-label" id="theme-label">配色主题</span><p>应用于工作区界面与代码编辑器。</p><div class="theme-options" role="group" aria-labelledby="theme-label"><button v-for="option in themeOptions" :key="option.value" class="theme-option" :class="'theme-' + option.value" :aria-pressed="preferences.theme === option.value" @click="setPreference('theme', option.value)"><span class="theme-thumbnail" aria-hidden="true"><span class="theme-title"><i></i><i></i><i></i></span><span class="theme-layout"><span class="theme-rail"></span><span class="theme-code"><i></i><i></i><i></i><i></i></span></span></span><span class="theme-option-label">{{ option.label }}<UiIcon v-if="preferences.theme === option.value" name="check" :size="15" /></span></button></div></div>
                <div class="setting-row"><div><label for="reduced-motion">减少动态效果</label><p>减少界面动画和过渡，保留必要的状态反馈。</p></div><input id="reduced-motion" class="toggle" type="checkbox" role="switch" :checked="preferences.reducedMotion" @change="setPreference('reducedMotion', $event.target.checked, $event)" /></div>
              </div>
              <div class="group-actions"><button class="ghost" @click="resetSection(['theme', 'reducedMotion'])">恢复本组默认值</button></div>
            </section>

            <section v-show="activeSection === 'editor'" aria-label="编辑器设置">
              <div class="setting-group"><h3>文字与排版</h3>
                <div class="setting-row"><div><label for="editor-font-size">代码字号</label><p>调整代码编辑区文字大小，范围 12–24 px。</p></div><select id="editor-font-size" :value="preferences.editorFontSize" @change="setPreference('editorFontSize', Number($event.target.value), $event)"><option v-for="size in 13" :key="size" :value="size + 11">{{ size + 11 }} px</option></select></div>
                <div class="setting-row"><div><label for="editor-tab-size">缩进宽度</label><p>使用空格缩进；改变显示与后续输入，不会重写已有文件。</p></div><select id="editor-tab-size" :value="preferences.editorTabSize" @change="setPreference('editorTabSize', Number($event.target.value), $event)"><option :value="2">2 个空格</option><option :value="4">4 个空格</option><option :value="8">8 个空格</option></select></div>
                <div class="setting-row"><div><label for="editor-word-wrap">自动换行</label><p>让长代码行适应编辑器宽度。</p></div><input id="editor-word-wrap" type="checkbox" class="toggle" role="switch" :checked="preferences.editorWordWrap === 'on'" @change="setPreference('editorWordWrap', $event.target.checked ? 'on' : 'off', $event)" /></div>
              </div>
              <div class="setting-group"><h3>辅助显示</h3>
                <div class="setting-row"><div><label for="editor-line-numbers">行号</label><p>显示绝对行号、相对行号，或隐藏行号。</p></div><select id="editor-line-numbers" :value="preferences.editorLineNumbers" @change="setPreference('editorLineNumbers', $event.target.value, $event)"><option value="on">显示行号</option><option value="relative">相对行号</option><option value="off">隐藏行号</option></select></div>
                <div class="setting-row"><div><label for="editor-minimap">代码缩略图</label><p>在编辑区右侧显示整个文件的概览。</p></div><input id="editor-minimap" type="checkbox" class="toggle" role="switch" :checked="preferences.editorMinimap" @change="setPreference('editorMinimap', $event.target.checked, $event)" /></div>
                <div class="setting-row"><div><label for="editor-whitespace">空白字符</label><p>显示空格和制表符，方便检查缩进。</p></div><select id="editor-whitespace" :value="preferences.editorWhitespace" @change="setPreference('editorWhitespace', $event.target.value, $event)"><option value="none">隐藏</option><option value="boundary">仅边界</option><option value="all">全部显示</option></select></div>
                <div class="setting-row"><div><label for="editor-ai-completion">AI 行内补全</label><p>使用代码助手当前模型，根据光标附近代码生成灰色建议。Tab 接受，Esc 取消；接受后保留为未保存草稿。</p></div><input id="editor-ai-completion" type="checkbox" class="toggle" role="switch" :checked="preferences.editorAiCompletion" @change="setPreference('editorAiCompletion', $event.target.checked, $event)" /></div>
              </div>
              <div class="code-preview"><div><UiIcon name="file-code" :size="15" />Workspace.java <span>字号与缩进预览</span></div><pre :style="{ fontSize: preferences.editorFontSize + 'px', whiteSpace: preferences.editorWordWrap === 'on' ? 'pre-wrap' : 'pre' }">{{ editorPreview }}</pre></div>
              <div class="group-actions"><button class="ghost" @click="resetSection(['editorFontSize', 'editorTabSize', 'editorWordWrap', 'editorMinimap', 'editorLineNumbers', 'editorWhitespace', 'editorAiCompletion'])">恢复编辑器默认值</button></div>
            </section>

            <section v-show="activeSection === 'models'" aria-label="模型与连接设置">
              <ModelProviders v-if="modelsVisited" ref="modelPanel" :readonly="!isAdmin" :focus-anchor="modelAnchor" :visible="visible !== false && activeSection === 'models' && !searchQuery.trim()" />
            </section>
            <section v-show="activeSection === 'agents'" aria-label="智能体协作设置">
      <section class="panel team-panel" aria-labelledby="agent-team-title">
        <div class="section-head"><h3 id="agent-team-title">智能体协作</h3><span class="section-note">主对话协调 · 后台子任务协作</span></div>
        <div v-if="teamLoading" class="loading-state" role="status">正在加载协作设置…</div>
        <form v-else-if="teamConfig" class="form team-form" novalidate @submit.prevent="saveAgentTeam">
          <fieldset class="form-fields" :disabled="teamSaving || !isAdmin">
            <div class="capacity-grid">
              <div class="field"><label for="agent-team-depth">最大递归深度</label><input id="agent-team-depth" v-model.number="teamForm.max_depth" type="number" min="1" max="8" step="1" inputmode="numeric" aria-describedby="agent-team-depth-hint" @input="teamNotice = ''" /><p id="agent-team-depth-hint" class="hint">Lead 为第 0 层，节点智能体为第 1 层。范围 1–8。</p></div>
              <div class="field"><label for="agent-team-parallel">并行子智能体上限</label><input id="agent-team-parallel" v-model.number="teamForm.max_parallel" type="number" min="1" max="16" step="1" inputmode="numeric" aria-describedby="agent-team-parallel-hint" @input="teamNotice = ''" /><p id="agent-team-parallel-hint" class="hint">同一项目的所有层级共享并发上限。范围 1–16。</p></div>
            </div>
          </fieldset>
          <div class="team-footer"><p v-if="!isAdmin" class="hint">仅管理员可修改协作设置。</p><p v-else class="hint">Lead 负责读取核查、任务委派与验收。新调度采用保存后的限制；降低并发不会中断正在执行的任务。</p><button v-if="isAdmin" class="primary" type="submit" :disabled="teamSaving || !teamChanged">{{ teamSaving ? '保存中…' : '保存协作设置' }}</button></div>
          <p v-if="teamNotice" class="team-success" role="status">{{ teamNotice }}</p>
        </form>
        <div v-if="teamError" class="team-error" role="alert"><span>{{ teamError }}</span><button v-if="!teamConfig" class="mini" :disabled="teamLoading" @click="loadAgentTeam">重试</button></div>
      </section>
      <section class="panel team-panel" aria-labelledby="agent-budget-title">
        <div class="section-head"><h3 id="agent-budget-title">任务与团队预算</h3><span class="section-note">高级设置 · 0 表示不限制</span></div>
        <div v-if="teamBudgetLoading" class="loading-state" role="status">正在加载任务预算…</div>
        <form v-else-if="teamBudgetConfig" class="form team-form" novalidate @submit.prevent="saveAgentTeamBudgets">
          <fieldset class="form-fields" :disabled="teamBudgetSaving || !isAdmin">
            <div class="capacity-grid">
              <div class="field"><label for="agent-budget-task-tokens">单次执行 Token 上限</label><input id="agent-budget-task-tokens" v-model.number="teamBudgetForm.task_tokens" type="number" min="0" max="10000000" step="1" inputmode="numeric" aria-describedby="agent-budget-task-tokens-hint" @input="teamBudgetNotice = ''" /><p id="agent-budget-task-tokens-hint" class="hint">每个智能体的每次执行独立计数；委派或继续派工会开启新的计数。</p></div>
              <div class="field"><label for="agent-budget-task-seconds">单次执行时间上限（秒）</label><input id="agent-budget-task-seconds" v-model.number="teamBudgetForm.task_seconds" type="number" min="0" max="86400" step="1" inputmode="numeric" aria-describedby="agent-budget-task-seconds-hint" @input="teamBudgetNotice = ''" /><p id="agent-budget-task-seconds-hint" class="hint">按实际经过时间计入，包括排队、审批和等待子任务。</p></div>
              <div class="field"><label for="agent-budget-team-tokens">团队总 Token 上限</label><input id="agent-budget-team-tokens" v-model.number="teamBudgetForm.team_tokens" type="number" min="0" max="100000000" step="1" inputmode="numeric" aria-describedby="agent-budget-team-tokens-hint" @input="teamBudgetNotice = ''" /><p id="agent-budget-team-tokens-hint" class="hint">Lead 的本次用户请求、所有递归子任务和自动续跑共享计数。</p></div>
              <div class="field"><label for="agent-budget-team-seconds">团队总时间上限（秒）</label><input id="agent-budget-team-seconds" v-model.number="teamBudgetForm.team_seconds" type="number" min="0" max="604800" step="1" inputmode="numeric" aria-describedby="agent-budget-team-seconds-hint" @input="teamBudgetNotice = ''" /><p id="agent-budget-team-seconds-hint" class="hint">从 Lead 本次用户请求开始计时；下一条明确的用户请求开启新预算。</p></div>
            </div>
            <p class="hint">Token 累计输入与输出。达到上限后不再发起下一次模型请求，正在进行的模型请求可能超过上限。默认均为 0，不限制。</p>
          </fieldset>
          <div class="team-footer"><p class="hint">{{ isAdmin ? '预算单独保存，供后续任务采用；具体委派还可以设置单次执行上限。' : '仅管理员可修改任务预算。' }}</p><button v-if="isAdmin" class="primary" type="submit" :disabled="teamBudgetSaving || !teamBudgetChanged">{{ teamBudgetSaving ? '保存中…' : '保存任务预算' }}</button></div>
          <p v-if="teamBudgetNotice" class="team-success" role="status">{{ teamBudgetNotice }}</p>
        </form>
        <div v-if="teamBudgetError" class="team-error" role="alert"><span>{{ teamBudgetError }}</span><button v-if="!teamBudgetConfig" class="mini" :disabled="teamBudgetLoading" @click="loadAgentTeamBudgets">重试</button></div>
      </section>
              <div class="settings-callout"><UiIcon name="git-branch" :size="18" /><div><strong>让任务规模与机器能力相匹配</strong><p>更高并发会增加模型请求与本机资源占用。深度控制任务可以继续拆分的层数，并不代表同时运行数量。</p></div></div>
            </section>
            <section v-show="activeSection === 'permissions'" id="execution-settings" aria-label="执行与权限设置"><ExecutionSettings v-if="permissionsVisited" :user="user" /></section>
            <section v-show="activeSection === 'extensions'" aria-label="工具与扩展设置">
              <ToolsView v-if="extensionsVisited" ref="toolsPanel" embedded :initial-tab="initialToolTab" :visible="visible !== false && activeSection === 'extensions' && !searchQuery.trim()" />
              <p class="section-footnote">工具是否开放给某个智能体，还取决于角色和会话权限。</p>
            </section>
            <section v-for="resourceSection in resourceSections" :id="`${resourceSection}-settings`" :key="resourceSection" v-show="activeSection === resourceSection" class="settings-resource" :aria-label="sections.find(section => section.id === resourceSection)?.label" tabindex="-1">
              <component :is="resourceViews[resourceSection]" v-if="visitedResources.has(resourceSection)" :ref="panel => { resourcePanels[resourceSection] = panel }" :user="user" v-bind="resourceSection === 'knowledge' ? { visible: visible !== false && activeSection === resourceSection && !searchQuery.trim() } : {}" />
            </section>
            <section v-show="activeSection === 'shortcuts'" aria-label="快捷键列表">
              <div id="shortcut-list" class="setting-group shortcut-list"><div v-for="shortcut in shortcuts" :key="shortcut.label" class="shortcut-row"><div><strong>{{ shortcut.label }}</strong><span>{{ shortcut.scope }}</span></div><kbd>{{ shortcut.keys }}</kbd></div><div class="shortcut-row"><div><strong>发送消息</strong><span>可在通用设置中修改</span></div><kbd>{{ preferences.sendKey === 'enter' ? 'Enter' : 'Ctrl / ⌘ + Enter' }}</kbd></div></div>
              <p class="section-footnote">以上为 Windows 快捷键。编辑器中的常见 Ctrl 组合键在 macOS 上使用 ⌘；运行和调试需要当前文件与运行环境支持。</p>
            </section>
            <section v-show="activeSection === 'system'" aria-label="关于与诊断设置">
              <div v-if="desktopAvailable" class="setting-group desktop-app-settings">
                <h3>桌面应用</h3>
                <p class="hint">工作台和运行环境由应用统一管理，可在这里查看状态、重启服务、读取日志和检查更新。</p>
                <button type="button" @click="emit('open-desktop')"><UiIcon name="server" :size="15" />应用状态与日志</button>
              </div>
              <div id="service-status" class="setting-group"><h3>服务连接</h3><div class="setting-row"><div><span class="setting-label">后端服务</span><p v-if="serviceError" class="err" role="alert">{{ serviceError }}</p><p v-else>{{ service?.ok ? '服务已连接 · v' + service.version : '尚未检查' }}<span v-if="serviceCheckedAt"> · 最近检查 {{ serviceCheckedAt }}</span></p></div><button :disabled="serviceLoading" @click="checkService"><UiIcon name="refresh" :size="14" />{{ serviceLoading ? '检查中…' : '检查连接' }}</button></div></div>
              <div id="settings-storage" class="setting-group"><h3>设置与数据</h3><div class="setting-row"><div><span class="setting-label">此浏览器的偏好</span><p>主题、输入方式与编辑器显示自动保存。清除浏览器站点数据后，这些偏好会恢复默认。</p></div><span class="subtle-badge">本地存储</span></div><div class="setting-row"><div><span class="setting-label">模型与服务配置</span><p>模型档案、密钥、权限和团队参数由后端保存。页面不会回填已保存的 API 密钥。</p></div><span class="subtle-badge">服务端</span></div></div>
              <div class="diagnostic-links"><button @click="selectSection('usage', 'usage-settings')"><UiIcon name="usage" :size="16" />查看模型用量</button><button v-if="isAdmin" @click="selectSection('audit', 'audit-settings')"><UiIcon name="audit" :size="16" />查看执行审计</button></div>
            </section>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
  </dialog>
  </Teleport>
</template>

<style scoped>

.settings-window {
  --settings-gutter: clamp(22px, 1.65vw, 32px);
  --settings-nav-size: clamp(14px, 1.02vw, 19px);
  --settings-selection: color-mix(in srgb, var(--text) 6%, var(--panel));
  width: min(72vw, 1382px);
  min-width: min(900px, calc(100vw - 44px));
  height: min(85.2dvh, 1142px);
  max-width: calc(100vw - 44px);
  max-height: calc(100dvh - 40px);
  box-sizing: border-box;
  padding: 0;
  margin: auto;
  overflow: hidden;
  background: var(--panel);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: clamp(13px, 1vw, 19px);
  box-shadow: 0 22px 52px rgb(27 40 56 / 15%), 0 4px 15px rgb(27 40 56 / 7%);
  -webkit-app-region: no-drag;
  app-region: no-drag;
}
:global(html:not([data-theme="dark"]) .settings-window) {
  --text: #1f2328; --text-2: #434e5b; --muted: #596675;
  --panel: #fff; --panel-soft: var(--panel); --bg: var(--panel);
  --border: #dce3e9; --border-strong: #c9d3df;
  --settings-card-outline: var(--border); --settings-nav-hover: var(--hover);
  --accent: #0969da; --accent-hover: #075bbf; --accent-soft: #eaf2ff;
}
.settings-window::backdrop { background: rgb(109 133 153 / 23%); backdrop-filter: saturate(.58); }
:global(html[data-theme="dark"] .settings-window::backdrop) { background: rgb(0 0 0 / 45%); }
.settings-page, .settings-workspace { height: 100%; min-height: 0; }
.settings-workspace {
  display: grid;
  grid-template: "sidebar header" auto "sidebar content" minmax(0, 1fr) / 26% minmax(0, 1fr);
}
button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; font-size: 13px; min-height: 32px; border-radius: 7px; }
.settings-sidebar {
  grid-area: sidebar;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: clamp(19px, 1.55vw, 30px) clamp(12px, .94vw, 18px) 20px;
  border-right: 1px solid var(--border);
  background: var(--panel);
}
.settings-account { display: flex; flex: none; gap: clamp(10px, .8vw, 15px); align-items: center; min-width: 0; padding: 0 clamp(7px, .6vw, 12px); }
.account-avatar {
  display: grid; place-items: center; flex: none;
  width: clamp(34px, 2.15vw, 42px); aspect-ratio: 1;
  border-radius: 50%; background: var(--panel-soft); border: 1px solid var(--border-strong);
  color: var(--text-2); font-size: clamp(15px, 1.06vw, 20px); font-weight: 600;
}
.settings-account > div { display: grid; gap: 2px; min-width: 0; }
.settings-account strong, .settings-account div > span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.settings-account strong { font-size: clamp(14px, .98vw, 18px); font-weight: 600; line-height: 1.4; }
.settings-account div > span { color: var(--muted); font-size: clamp(12px, .88vw, 16px); line-height: 1.4; }
.settings-search {
  flex: none; display: flex; align-items: center; gap: 10px;
  height: clamp(34px, 2.23vw, 43px); margin-block: clamp(14px, 1vw, 20px);
  min-width: 0; padding: 0 clamp(10px, .8vw, 16px); border: 1px solid var(--border-strong);
  border-radius: 9px; background: var(--panel); color: var(--muted);
}
.settings-search:focus-within { border-color: color-mix(in srgb, var(--accent) 52%, var(--border-strong)); }
.settings-search input { width: 100%; min-width: 0; height: 100%; min-height: 0; padding: 0; font-size: clamp(13px, .92vw, 17px); border: 0; background: transparent; color: var(--text); border-radius: 0; box-shadow: none; outline: none; }
.settings-search input::-webkit-search-cancel-button { -webkit-appearance: none; }
.search-clear, .settings-close { flex: none; padding: 0; border: 0; background: transparent; color: var(--muted); box-shadow: none; }
.search-clear { width: 24px; height: 24px; min-height: 24px; }
.settings-close { width: 32px; height: 32px; min-height: 32px; }
.settings-close:hover, .search-clear:hover { color: var(--text); background: var(--settings-selection); }
.settings-sidebar nav { min-height: 0; overflow-y: auto; overscroll-behavior: contain; scrollbar-width: thin; }
.settings-nav-group { margin: 0; }
.settings-nav-break { margin-top: clamp(10px, 1.4vw, 26px); }
.settings-nav-item {
  justify-content: flex-start; width: 100%; min-height: clamp(36px, 2.5vw, 48px);
  padding: 7px clamp(10px, .85vw, 16px); gap: clamp(9px, .7vw, 14px);
  border: 0; border-radius: 8px; box-shadow: none; background: transparent;
  text-align: start; color: var(--text); font-size: var(--settings-nav-size); font-weight: 400;
}
.settings-nav-item > span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.settings-nav-item > svg { color: var(--muted); }
.settings-nav-item > svg:first-child { width: clamp(17px, 1.12vw, 22px); height: auto; }
.settings-nav-item:hover, .settings-nav-children button:hover { background: var(--settings-nav-hover, var(--panel-soft)); }
.settings-nav-item[aria-current="page"], .settings-nav-children button[aria-current="page"] { background: var(--settings-selection); color: var(--text); }
.settings-nav-item[aria-expanded="true"] .nav-chevron { transform: rotate(90deg); }
.settings-nav-children { margin: 3px 0 6px 20px; padding-left: 7px; border-left: 1px solid var(--border); }
.settings-nav-children button { display: flex; width: 100%; justify-content: flex-start; font-weight: 400; text-align: start; min-height: 33px; padding: 5px 12px; border: 0; box-shadow: none; background: transparent; color: var(--text-2); }
.settings-mobile-category { display: none; }
.settings-header { grid-area: header; min-width: 0; display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: clamp(14px, 1.22vw, 24px) calc(var(--settings-gutter) - 6px) clamp(10px, .85vw, 17px) var(--settings-gutter); }
.settings-header h2 { margin: 0; font-size: clamp(16px, 1.1vw, 21px); line-height: 1.4; font-weight: 600; color: var(--text); }
.settings-content { grid-area: content; min-width: 0; min-height: 0; padding: clamp(17px, 1.35vw, 26px) var(--settings-gutter) 32px; overflow: auto; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: var(--border-strong) transparent; scrollbar-gutter: stable; }
.settings-content-inner { width: 100%; min-width: 0; }
.search-summary { margin: 0 0 18px; color: var(--muted); font-size: 14px; overflow-wrap: anywhere; }
#settings-active-panel { min-width: 0; }
.setting-group { margin-bottom: clamp(24px, 2vw, 40px); min-width: 0; }
.setting-group > h3 { margin: 0; padding: 0 0 8px; font-size: clamp(14px, 1vw, 18px); line-height: 1.5; font-weight: 600; color: var(--text); }
.setting-row { display: flex; align-items: center; justify-content: space-between; min-width: 0; gap: 24px; padding: clamp(14px, 1.25vw, 24px) 0; }
.setting-row > div:first-child { flex: 1; min-width: 0; }
.setting-row label, .setting-label { font-size: clamp(14px, .95vw, 18px); font-weight: 550; color: var(--text); }
.setting-row p, .theme-setting > p { margin: 4px 0 0; color: var(--muted); font-size: clamp(13px, .9vw, 17px); line-height: 1.55; overflow-wrap: anywhere; }
.setting-row select { width: 190px; flex: none; max-width: 100%; min-height: 34px; font-size: 13px; padding: 6px 30px 6px 10px; border-radius: 8px; }
.toggle { --track: clamp(38px, 2.84vw, 54px); appearance: none; flex: none; position: relative; width: var(--track); min-width: 0; height: calc(var(--track) / 2); min-height: 0; border-radius: 999px; padding: 0; border: 1px solid var(--border-strong); background: var(--settings-selection); cursor: pointer; }
.toggle::after { content: ''; position: absolute; inset-block: 2px; left: 2px; width: 52%; border-radius: 999px; background: white; box-shadow: 0 1px 3px #0002; transition: transform .15s ease; }
.toggle:checked { background: var(--accent); border-color: var(--accent); }.toggle:checked::after { transform: translateX(calc(var(--track) * .48 - 5px)); }
.toggle:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.settings-callout { display: flex; gap: 10px; align-items: flex-start; padding: 13px 15px; margin: 18px 0; border: 1px solid var(--border); border-radius: 6px; background: var(--panel); color: var(--muted); }
.settings-callout > svg { margin-top: 2px; }
.settings-callout strong { color: var(--text-2); font-size: 12px; font-weight: 500; }
.settings-callout p { margin: 5px 0 0; line-height: 1.7; font-size: 12px; }
.group-actions { display: flex; justify-content: flex-end; margin: 14px 0 28px; }
.group-actions button { font-size: 11px; color: var(--muted); border: 0; background: transparent; padding: 5px 0; }
.group-actions button:hover { color: var(--accent); }
.quick-settings { margin-top: 8px; }
.quick-settings > button { width: 100%; justify-content: flex-start; text-align: left; padding: 12px 8px; gap: 12px; color: var(--muted); background: var(--panel); border: 0; border-bottom: 1px solid var(--border); border-radius: 0; }
.quick-settings > button:hover { background: var(--hover); }
.quick-settings button > span { flex: 1; display: grid; gap: 3px; }
.quick-settings strong { font-size: 12px; font-weight: 500; color: var(--text); }
.quick-settings small { font-size: 11px; color: var(--muted); }
.theme-setting { padding: 17px 0 24px; }
.theme-options { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-top: 16px; }
.theme-option { min-width: 0; padding: 7px; flex-direction: column; gap: 10px; border: 1px solid var(--border-strong); background: var(--panel); color: var(--text-2); border-radius: 7px; }
.theme-option[aria-pressed=true] { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); color: var(--accent); }
.theme-thumbnail { display: block; width: 100%; height: 94px; overflow: hidden; border: 1px solid #dce1e9; border-radius: 4px; background: #fff; }
.theme-title { display: flex; height: 15px; align-items: center; padding: 0 5px; gap: 3px; border-bottom: 1px solid #e2e6ed; background: #fff; }
.theme-title i { width: 3px; height: 3px; border-radius: 50%; background: #a6b0bf; }
.theme-layout { display: flex; height: calc(100% - 15px); }
.theme-rail { width: 24%; border-right: 1px solid #e2e6ed; background: #fff; }
.theme-code { flex: 1; padding: 13px 10px; display: flex; flex-direction: column; gap: 6px; }
.theme-code i { width: 72%; height: 3px; border-radius: 3px; background: #b6c6f5; }
.theme-code i:nth-child(2) { width: 51%; background: #b4d4c7; margin-left: 7px; }
.theme-code i:nth-child(3) { width: 68%; margin-left: 7px; }
.theme-code i:nth-child(4) { width: 36%; background: #d6bfeb; }
.theme-dark .theme-thumbnail, .theme-dark .theme-title, .theme-dark .theme-rail { background: #252932; border-color: #414752; }
.theme-system .theme-thumbnail { background: linear-gradient(90deg, #fff 50%, #252932 50%); }
.theme-system .theme-title { background: linear-gradient(90deg, #fff 50%, #252932 50%); }
.theme-option-label { display: flex; align-items: center; width: 100%; padding: 0 3px 3px; font-size: 12px; }
.theme-option-label svg { margin-left: auto; }
.code-preview { border: 1px solid var(--border); border-radius: 6px; overflow: hidden; }
.code-preview > div { display: flex; align-items: center; gap: 7px; padding: 10px 14px; border-bottom: 1px solid var(--border); font-size: 12px; color: var(--text-2); }
.code-preview > div span { margin-left: auto; color: var(--muted); font-size: 10px; }
.code-preview pre { margin: 0; padding: 18px; line-height: 1.7; overflow-x: auto; background: var(--panel); }
.preference-notice { display: flex; align-items: center; gap: 6px; margin: -12px 0 18px; font-size: 12px; color: var(--ok); }
.feedback { border: 1px solid var(--border); border-radius: 6px; padding: 10px 12px; margin: 0 0 18px; font-size: 12px; overflow-wrap: anywhere; }
.feedback.error { background: var(--err-soft); color: var(--err); }
.err { color: var(--err); }
.search-results { border-top: 1px solid var(--border); }
.search-result { display: flex; justify-content: space-between; width: 100%; padding: 14px 8px; border: 0; border-bottom: 1px solid var(--border); border-radius: 0; text-align: left; background: var(--panel); color: var(--muted); }
.search-result div { display: grid; gap: 5px; }
.search-result span { font-size: 11px; color: var(--muted); }.search-result strong { font-size: 13px; font-weight: 500; color: var(--text); }
.search-result:hover { background: var(--hover); }
.panel { min-width: 0; margin-bottom: 28px; background: var(--panel); }
.section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; border-bottom: 1px solid var(--border); padding: 0 0 11px; }
.section-head h3 { margin: 0; font-size: 13px; font-weight: 600; }.section-note { color: var(--muted); font-size: 10px; }
.form { padding: 18px 0 0; }.form-fields { border: 0; padding: 0; margin: 0; min-width: 0; display: grid; gap: 15px; }
.capacity-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
.field { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.field label { font-size: 12px; color: var(--text); font-weight: 500; }.field input { min-height: 32px; padding: 6px 10px; font-size: 12px; width: 100%; min-width: 0; border-radius: 6px; font-variant-numeric: tabular-nums; }
.hint { color: var(--muted); margin: 0; font-size: 11px; line-height: 1.7; overflow-wrap: anywhere; }
.team-footer { margin-top: 18px; display: flex; align-items: center; gap: 18px; justify-content: space-between; }
.team-footer .hint { max-width: 470px; }.team-footer button { flex: none; }
.team-error { display: flex; align-items: center; gap: 12px; font-size: 12px; color: var(--err); padding-top: 12px; }.team-error span { flex: 1; overflow-wrap: anywhere; }.team-success { font-size: 12px; color: var(--ok); }
.loading-state { padding: 24px 0; color: var(--muted); font-size: 12px; }
.shortcut-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 13px 0; border-bottom: 1px solid var(--border); }
.shortcut-row div { display: grid; gap: 3px; }.shortcut-row strong { font-size: 12px; font-weight: 500; }.shortcut-row span { color: var(--muted); font-size: 11px; }
.shortcut-row kbd { border: 1px solid var(--border); border-bottom-width: 2px; border-radius: 4px; padding: 3px 6px; font-size: 11px; white-space: nowrap; color: var(--text-2); background: var(--panel); }
.section-footnote { font-size: 11px; line-height: 1.7; color: var(--muted); }
.subtle-badge { flex: none; font-size: 11px; color: var(--muted); }
.desktop-app-settings .hint { margin: 12px 0; }.diagnostic-links { display: flex; gap: 10px; flex-wrap: wrap; }
.settings-resource { outline: none; min-width: 0; }
.settings-resource :deep(.page) { padding: 0; margin: 0; min-width: 0; max-width: none; height: auto; flex: initial; overflow: visible; background: var(--panel); }
.settings-resource :deep(.page-content) { max-width: none; }
.settings-resource :deep(.page-header) { justify-content: flex-end; margin-bottom: 16px; }.settings-resource :deep(.page-header-copy) { display: none; }
.settings-resource :deep(.card), .settings-resource :deep(.panel) { background: var(--panel); box-shadow: none; border-radius: 6px; }
.settings-resource :deep(input), .settings-resource :deep(select), .settings-resource :deep(textarea), .settings-resource :deep(button) { font-size: 12px; border-radius: 6px; }
.settings-content :deep(.tools-embedded .stats) { padding: 12px 0; background: var(--panel); box-shadow: none; border-radius: 6px; }
.settings-content :deep(.tools-embedded .stat-value) { font-size: 20px; }
.settings-content :deep(.tools-embedded .catalog-panel) { border-radius: 6px; box-shadow: none; }
.settings-content :deep(.tools-embedded .item) { background: var(--panel); }

@media (max-width: 960px) {
  .settings-window { width: calc(100vw - 40px); height: min(90dvh, 1000px); }
  .settings-workspace { grid-template-columns: clamp(168px, 25%, 228px) minmax(0, 1fr); }
  .setting-row { gap: 16px; }
  .setting-row select { width: 152px; }
}
@media (max-width: 740px) {
  .settings-window { --settings-gutter: 18px; }
  .capacity-grid { grid-template-columns: 1fr; }
  .team-footer { flex-wrap: wrap; }
  .team-footer button { margin-left: auto; }
  .theme-options { gap: 8px; }
  .theme-thumbnail { height: 70px; }
  .theme-code { padding: 12px 6px; }
}
@media (max-width: 660px) {
  .settings-window { --settings-gutter: 16px; width: calc(100vw - 20px); max-width: none; min-width: 0; height: calc(100dvh - 24px); max-height: none; border-radius: 12px; }
  .settings-workspace { grid-template: "header" auto "sidebar" auto "content" minmax(0, 1fr) / minmax(0, 1fr); }
  .settings-header { padding: 12px 10px 6px 16px; }
  .settings-sidebar { display: grid; grid-template-columns: minmax(0, 1fr) minmax(112px, 39%); gap: 8px; border: 0; padding: 0 16px 12px; border-bottom: 1px solid var(--border); }
  .settings-account, .settings-sidebar nav { display: none; }
  .settings-search { height: 35px; margin: 0; padding-inline: 9px; }
  .settings-mobile-category { display: block; min-width: 0; }
  .settings-mobile-category > span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .settings-mobile-category select { display: flex; align-items: center; justify-content: space-between; width: 100%; max-width: 100%; height: 35px; min-height: 35px; padding: 4px 8px; font-size: 13px; border-radius: 8px; }
  .settings-content { padding-block: 18px 24px; }
  .setting-row { flex-wrap: wrap; }
  .setting-row > div:first-child { flex-basis: calc(100% - 66px); }
  .setting-row select { width: 100%; }
  .section-head { align-items: flex-start; flex-direction: column; gap: 4px; }
  .shortcut-row { gap: 8px; }
  .shortcut-row kbd { font-size: 10px; }
}
@media (prefers-reduced-motion: reduce) { .toggle::after { transition: none; } }
</style>
