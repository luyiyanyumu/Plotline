<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { nativeDesignBridgeScript } from '../../lib/frontendDesign.js'
import bootstrap from '../../lib/odooCanvasBootstrap.js?raw'
import mail from '../../lib/odooCanvasMail.js?raw'
import subviews from '../../lib/odooCanvasSubviews.js?raw'
import renderer from '../../lib/odooCanvasRenderer.js?raw'

const props = defineProps({
  native: { type: Object, required: true },
  nodes: { type: Array, required: true },
  edits: { type: Array, required: true },
  picked: { type: String, default: '' },
  interactive: Boolean,
  designChannel: { type: String, default: '' },
  scopeClass: { type: String, default: '' },
  mode: { type: String, default: 'edit' },
})
const emit = defineEmits(['pick', 'design-frame'])
const frame = ref(null)
const page = ref('')
const error = ref('')
const busy = ref(true)
const notices = ref([])
let port, timer, deadline, sequence = 0

function waitingForRuntime() {
  clearTimeout(deadline)
  deadline = setTimeout(() => {
    busy.value = false
    error.value = '本地渲染器未在限定时间内返回画面。'
  }, 30000)
}

function buildPage() {
  const nonce = crypto.randomUUID().replaceAll('-', '')
  const base = new URL('/third-party/odoo-19/', location.href).href
  const policy = `default-src 'none'; script-src 'nonce-${nonce}' 'unsafe-eval'; style-src 'unsafe-inline' ${base}; img-src data: ${base}; font-src data: ${base}; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; worker-src 'none'; object-src 'none'`
  const code = src => `<script nonce="${nonce}">${src.replace(/<\/script/gi, '<\\/script')}<\/script>`
  const asset = name => `<script nonce="${nonce}" src="${base}${name}"><\/script>`
  const bridge = nativeDesignBridgeScript(props.designChannel, props.mode, props.native.kind)
  const editor = bridge ? `<style id="code-agent-design-style" data-code-agent-design="style"></style>${code(bridge)}` : ''
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}"><link rel="stylesheet" href="${base}runtime.css"><style>html,body,#view{height:100%;margin:0}#view>.o_content{min-height:0;overflow:auto}.pl-picked{outline:2px solid #4d6df3!important;outline-offset:-2px}</style><style id="project-styles"></style>${editor}</head><body class="o_web_client"><div class="o_action_manager"><main id="view"></main></div>${code(bootstrap)}${asset('runtime.js')}${asset('templates.js')}${asset('zh_CN.js')}${code(mail)}${code(subviews)}${code(renderer)}</body></html>`
}
function sendRender() {
  if (!port) return
  busy.value = true
  error.value = ''
  waitingForRuntime()
  const payload = { native: props.native, nodes: props.nodes, edits: props.edits, picked: props.picked, interactive: props.interactive, mode: props.mode, scopeClass: props.scopeClass }
  port.postMessage({type: 'render', sequence: ++sequence, payload: JSON.parse(JSON.stringify(payload))})
}
function connect() {
  if (!page.value || !frame.value?.contentWindow) return
  port?.close()
  const channel = new MessageChannel()
  port = channel.port1
  port.onmessage = ({data}) => {
    if (data?.sequence !== sequence) return
    if (data.type === 'pick') emit('pick', data.id)
    if (data.type === 'rendered' || data.type === 'error') {
      clearTimeout(deadline)
      busy.value = false
      error.value = data.type === 'error' ? data.message : ''
      notices.value = data.warnings || []
    }
  }
  frame.value.contentWindow.postMessage({type: 'plotline-odoo-connect'}, '*', [channel.port2])
  if (props.designChannel) emit('design-frame', frame.value)
  sendRender()
}
function restart() {
  clearTimeout(timer)
  port?.close()
  port = null
  busy.value = true
  error.value = ''
  notices.value = []
  waitingForRuntime()
  page.value = buildPage()
}
onMounted(restart)
watch(() => props.designChannel, restart)
watch([() => props.native, () => props.nodes, () => props.edits, () => props.scopeClass], () => {
  clearTimeout(timer)
  timer = setTimeout(sendRender, 80)
})
watch([() => props.picked, () => props.interactive, () => props.mode], ([picked, interactive, mode]) => {
  port?.postMessage({type: 'select', picked, interactive, mode})
})
onBeforeUnmount(() => { clearTimeout(timer); clearTimeout(deadline); port?.close(); emit('design-frame', null) })
function scrollContent({ x, y, deltaX, deltaY }) {
  if (props.mode !== 'edit' || !port) return
  port.postMessage({ type: 'scroll', sequence, x, y, deltaX, deltaY })
}
defineExpose({scrollContent})
</script>

<template>
  <div class="native-host">
    <p v-if="error" role="alert">无法渲染此原生视图。{{ error }} <button type="button" @click="restart">重试</button></p>
    <p v-else-if="busy" role="status">正在渲染原生视图…</p>
    <details v-if="native.warnings?.length || notices.length">
      <summary>本地预览说明</summary>
      <div v-for="item in [...(native.warnings || []), ...notices]" :key="item">{{ item }}</div>
    </details>
    <iframe v-if="page" ref="frame" sandbox="allow-scripts" referrerpolicy="no-referrer" :srcdoc="page" title="原生业务界面" @load="connect" />
  </div>
</template>

<style scoped>
.native-host { flex: 1; display: flex; min-height: 240px; flex-direction: column; }
.native-host iframe { display: block; width: 100%; flex: 1; min-height: 240px; border: 0; }
.native-host p, .native-host details { padding: 6px 12px; margin: 0; font-size: var(--fs-xs); color: var(--muted); }
.native-host details { max-height: 8em; overflow: auto; }
</style>
