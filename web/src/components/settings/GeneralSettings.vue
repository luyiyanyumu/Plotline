<script setup>
import { computed, ref, watch } from 'vue'
import { api } from '../../api.js'
import AgentLogo from '../ui/AgentLogo.vue'
import UiIcon from '../ui/UiIcon.vue'

const props = defineProps({
  preferences: { type: Object, required: true },
  visible: Boolean,
  desktopAvailable: Boolean,
  desktopState: { type: Object, default: null },
})
const emit = defineEmits(['preference', 'reset', 'navigate', 'open-desktop'])
const themeNames = { light: '浅色', dark: '深色', system: '跟随系统' }
const themePreview = '/brand/theme-preview-'
const colors = ['--err', '--warn', '--ok', '--accent', '--muted', '--text']
const appStatus = computed(() => {
  if (!props.desktopAvailable) return '通过浏览器访问工作台。'
  const services = props.desktopState?.services || []
  if (services.length && services.every(service => service.state === 'healthy')) return '工作台与本地服务运行正常。'
  if (services.some(service => ['unhealthy', 'foreign', 'stopped'].includes(service.state))) return '部分服务需要检查。'
  return '桌面工作台'
})

const projectsRoot = ref('')
const readingPath = ref(false)
const pathError = ref('')
const pathInput = ref(null)
const copyStatus = ref('')
async function loadPath() {
  if (readingPath.value) return
  readingPath.value = true
  pathError.value = ''
  try {
    const meta = await api.code.meta()
    projectsRoot.value = typeof meta?.projects_root === 'string' ? meta.projects_root : ''
    if (!projectsRoot.value) pathError.value = '服务未提供默认项目目录。'
  } catch {
    pathError.value = '未能读取默认项目目录。'
  } finally {
    readingPath.value = false
  }
}
watch(() => props.visible, visible => {
  if (visible && !projectsRoot.value) void loadPath()
  if (!visible) copyStatus.value = ''
}, { immediate: true })

async function copyPath() {
  try {
    await navigator.clipboard.writeText(projectsRoot.value)
    copyStatus.value = '已复制目录路径。'
  } catch {
    pathInput.value?.focus()
    pathInput.value?.select()
    copyStatus.value = '已选中目录路径，可使用复制快捷键。'
  }
}
</script>

<template>
  <div class="general-settings">
    <div class="release-card">
      <span class="release-mark"><AgentLogo :wordmark="false" :size="38" /></span>
      <div class="release-copy">
        <strong>Plotline<span v-if="desktopState?.version"> v{{ desktopState.version }}</span></strong>
        <p>{{ appStatus }}</p>
      </div>
      <button v-if="desktopAvailable" type="button" @click="emit('open-desktop')">应用状态</button>
      <button v-else type="button" @click="emit('navigate', 'system', 'service-status')">连接诊断</button>
    </div>

    <div class="preference-line">
      <div><label for="general-animations">界面动画</label><p id="general-animations-help">在工作台中显示过渡和动效。</p></div>
      <button id="general-animations" type="button" class="switch" role="switch" aria-label="界面动画" aria-describedby="general-animations-help"
        :aria-checked="!preferences.reducedMotion" @click="emit('preference', 'reducedMotion', !preferences.reducedMotion)"></button>
    </div>

    <div id="general-project-location" class="preference-block" tabindex="-1">
      <h3>项目存储位置</h3>
      <p>新建项目默认保存在此目录。</p>
      <div class="path-surface">
        <UiIcon name="folder" :size="19" />
        <template v-if="projectsRoot">
          <input ref="pathInput" :value="projectsRoot" :title="projectsRoot" aria-label="默认项目目录" readonly spellcheck="false" />
          <button type="button" class="text-action" aria-label="复制项目目录路径" @click="copyPath">复制</button>
        </template>
        <template v-else>
          <span class="path-status" role="status">{{ pathError || '正在读取目录…' }}</span>
          <button v-if="pathError" type="button" class="text-action" @click="loadPath">重试</button>
        </template>
      </div>
      <p v-if="copyStatus" class="copy-feedback" role="status">{{ copyStatus }}</p>
    </div>

    <div class="preference-block">
      <h3>当前主题</h3>
      <p>自定义工作台和代码编辑器的配色。</p>
      <div class="theme-surface">
        <picture aria-hidden="true">
          <source v-if="preferences.theme === 'system'" media="(prefers-color-scheme: dark)" :srcset="themePreview + 'dark.webp'" />
          <img :src="themePreview + (preferences.theme === 'dark' ? 'dark' : 'light') + '.webp'" alt="" />
        </picture>
        <div class="theme-info">
          <strong>{{ themeNames[preferences.theme] }}</strong>
          <span class="palette" aria-hidden="true"><i v-for="color in colors" :key="color" :style="{ backgroundColor: 'var(' + color + ')' }"></i></span>
        </div>
        <button type="button" @click="emit('navigate', 'appearance', 'theme')">更改主题</button>
      </div>
    </div>

    <div class="preference-line">
      <div><label for="send-key">发送消息的按键</label><p id="general-send-help">用于代码助手，Shift + Enter 始终换行。</p></div>
      <select id="send-key" :value="preferences.sendKey" aria-describedby="general-send-help" @change="emit('preference', 'sendKey', $event.target.value, $event)">
        <option value="enter">Enter 发送</option><option value="ctrl-enter">Ctrl / ⌘ + Enter 发送</option>
      </select>
    </div>
    <div class="preference-line">
      <div><label for="general-word-wrap">编辑器自动换行</label><p id="general-wrap-help">将较长的代码行折叠显示在当前宽度内。</p></div>
      <button id="general-word-wrap" type="button" class="switch" role="switch" aria-label="编辑器自动换行" aria-describedby="general-wrap-help"
        :aria-checked="preferences.editorWordWrap === 'on'" @click="emit('preference', 'editorWordWrap', preferences.editorWordWrap === 'on' ? 'off' : 'on')"></button>
    </div>

    <div id="default-view" class="preference-line" tabindex="-1">
      <div><h3>起始页面</h3><p>启动后进入代码工作区。</p></div><span class="start-page">代码工作区</span>
    </div>
    <div class="preference-line reset-line">
      <div><h3>个人偏好</h3><p>此页的输入、动效和换行偏好会自动保存在本机。</p></div>
      <button type="button" @click="emit('reset', ['sendKey', 'reducedMotion', 'editorWordWrap'])">恢复本组默认值</button>
    </div>
  </div>
</template>

<style scoped>
.general-settings { --general-pad: clamp(12px, 1vw, 18px); display: grid; gap: clamp(32px, 3.25vw, 58px); min-width: 0; padding-bottom: 12px; color: var(--text); font-size: clamp(14px, 1.04vw, 18px); line-height: 1.45; }
.general-settings h3, .general-settings label, .general-settings strong { margin: 0; color: var(--text); font-size: inherit; line-height: 1.45; font-weight: 600; }
.general-settings p { margin: 4px 0 0; color: var(--muted); overflow-wrap: anywhere; }
.general-settings button:not(.switch), .general-settings select { flex: none; width: auto; max-width: 100%; height: auto; min-height: clamp(32px, 2.25vw, 41px); border: 1px solid var(--border-strong); border-radius: 9px; padding: 5px 12px; color: var(--text); background: var(--panel-soft); font: inherit; font-size: .93em; font-weight: 500; line-height: 1.4; box-shadow: 0 1px 2px rgb(27 35 43 / 5%); }
.general-settings button:not(.switch):hover, .general-settings select:hover { background: var(--hover); }
.general-settings :is(button,select,input):focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.release-card, .path-surface, .theme-surface, .preference-line { display: flex; align-items: center; gap: 14px; min-width: 0; }
.release-card { border: 1px solid var(--border); border-radius: 11px; padding: var(--general-pad); }
.release-mark { display: grid; place-items: center; flex: none; width: clamp(48px, 3.8vw, 68px); aspect-ratio: 1; border: 1px solid var(--border); border-radius: 22%; background: var(--panel-soft); }
.release-copy { flex: 1; min-width: 0; }
.general-settings .release-copy p { margin-top: 3px; }
.preference-line { justify-content: space-between; gap: 18px; }
.preference-line > div { min-width: 0; }
.switch { position: relative; flex: none; width: 47px; height: 26px; min-height: 0; padding: 0; border-radius: 20px; border: 1px solid var(--border-strong); background: var(--hover); box-shadow: none; }
.switch::after { position: absolute; content: ''; display: block; width: 23px; height: 18px; top: 3px; left: 3px; border-radius: 14px; background: #fff; box-shadow: 0 1px 2px #17212e25; transition: transform 130ms ease; }
.switch[aria-checked="true"] { background: var(--accent); border-color: var(--accent); }
.switch[aria-checked="true"]::after { transform: translateX(16px); }
.switch:focus-visible { outline-offset: 3px; }
.path-surface, .theme-surface { margin-top: 10px; color: var(--text-2); border-radius: 9px; background: var(--panel-soft); padding: var(--general-pad); }
.path-surface, .theme-surface { box-shadow: inset 0 0 0 1px var(--settings-card-outline, transparent); }
.path-surface { gap: 9px; min-height: 51px; }
.path-surface input { flex: 1; width: 0; min-width: 0; padding: 0; height: auto; min-height: 0; color: var(--text); background: transparent; border: 0; border-radius: 2px; box-shadow: none; font: 1em/1.5 var(--font-mono, Consolas, monospace); text-overflow: ellipsis; }
.path-status { flex: 1; }
.general-settings .text-action { min-height: 28px; padding: 3px 6px; border: 0; box-shadow: none; color: var(--text-2); }
.copy-feedback { font-size: .9em; }
.theme-surface { padding: var(--general-pad); }
.theme-surface picture { width: clamp(96px, 8.2vw, 145px); aspect-ratio: 1.65; flex: none; display: block; border: 1px solid var(--border-strong); border-radius: 6px; background: var(--panel); overflow: hidden; }
.theme-surface img { width: 100%; height: 100%; display: block; object-fit: cover; }
.theme-info { flex: 1; min-width: 0; }
.palette { display: flex; gap: 3px; margin-top: 5px; }
.palette i { width: .76em; height: .76em; border-radius: 3px; }
.start-page { flex: none; color: var(--text-2); }
.reset-line { border-top: 1px solid var(--border); padding-top: 20px; }
@media (max-width: 640px) {
  .general-settings { gap: 27px; }
  .release-card, .theme-surface { gap: 9px; }
  .release-mark { width: 42px; }
  .release-mark :deep(img) { width: 31px; height: 31px; }
  .general-settings button:not(.switch), .general-settings select { padding-inline: 8px; }
  .theme-surface picture { width: 75px; }
  .preference-line:has(select), .reset-line { flex-wrap: wrap; gap: 8px; }
  .preference-line:has(select) select { max-width: 100%; }
}
@media (prefers-reduced-motion: reduce) { .switch::after { transition: none; } }
</style>
