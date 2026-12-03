import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createSSRApp } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

let server, Layout
const form = { id: 'request:form', module: 'requests', path: 'requests/views/main.xml', title: '采购申请', kind: 'form' }
const list = { ...form, id: 'request:list', title: '采购清单', kind: 'list' }
const render = props => renderToString(createSSRApp(Layout, { views: [form, list], selectedId: form.id, ...props }))

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../', import.meta.url)), configFile: false, plugins: [vue()],
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  })
  Layout = (await server.ssrLoadModule('/src/components/code/DesignSourceLayout.vue')).default
})
after(() => server?.close())

test('renders only source-defined labels, groups and controls', async () => {
  const html = await render({ nodes: [
    { type: 'group', label: '基本信息', children: [{ type: 'field', label: '<img src=x>' }] },
    { type: 'action', label: '审批' },
    { type: 'tabs', children: [
      { type: 'tab', label: '明细', children: [{ type: 'field', label: '数量' }] },
      { type: 'tab', label: '附件', children: [{ type: 'field', label: '附件名称' }] },
    ] },
  ] })
  assert.match(html, /requests\/views\/main\.xml/)
  assert.match(html, /基本信息/)
  assert.match(html, /&lt;img src=x&gt;/)
  assert.doesNotMatch(html, /<img|<iframe|<form|<input/)
  assert.match(html, /<button[^>]*disabled[^>]*>审批<\/button>/)
  assert.match(html, /role="tab"[^>]*aria-selected="true"[^>]*>明细/)
  assert.match(html, /role="tab"[^>]*aria-selected="false"[^>]*>附件/)
  assert.match(html, /数量/)
  assert.doesNotMatch(html, /附件名称/)
})

test('renders list fields as column headers for flat and nested layouts', async () => {
  const columns = [{ type: 'field', label: '项目编号' }, { type: 'field', label: '申请日期' }]
  for (const nodes of [columns, [{ type: 'list', label: '项目', children: columns }]]) {
    const html = await render({ selectedId: list.id, nodes })
    assert.equal((html.match(/<table\b/g) || []).length, 1)
    const headers = [...html.matchAll(/<th\b[^>]*scope="col"[^>]*>(.*?)<\/th>/gs)].map(match => match[1].replace(/<!--[\s\S]*?-->/g, ''))
    assert.deepEqual(headers, ['项目编号', '申请日期'])
    assert.match(html, /仅展示列表结构/)
  }
})

test('native layouts select the offline renderer, including when the view cannot run locally', async () => {
  const props = { projectId: 'fixture', revision: 'v1', nodes: [{type: 'field', label: '结构占位'}] }
  const native = { arch: '<form/>', kind: 'form', warnings: ['使用模拟汇率'] }
  const html = await render({...props, native})
  assert.match(html, /原生视图 · 本地模拟数据/)
  assert.match(html, /正在渲染原生视图/)
  assert.match(html, /<input[^>]*aria-label="显示名称"[^>]*disabled/)
  assert.match(html, /<button[^>]*disabled[^>]*>上移<\/button>/)
  assert.match(html, /<button[^>]*disabled[^>]*>下移<\/button>/)
  assert.doesNotMatch(await render({...props, native, mode: 'acceptance'}), /aria-label="显示名称"/)
  assert.match(html, /使用模拟汇率/)
  assert.doesNotMatch(html, /结构占位/)
  const unsupported = await render({...props, native: {...native, unavailableReason: '当前版本不匹配'}})
  assert.match(unsupported, /当前版本不匹配/)
  assert.doesNotMatch(unsupported, /结构占位|正在渲染原生视图|保存布局/)
})

test('only source-addressable nodes in a writable revision become edit targets', async () => {
  const props = {projectId: 'fixture', revision: 'version-1', nodes: [
    {type: 'action', nodeId: 'button-node', label: '审核'},
    {type: 'field', nodeId: 'field-node', label: '仓库'},
    {type: 'heading', label: '订单'},
  ]}
  const html = await render(props)
  assert.match(html, /data-node-id="button-node"/)
  assert.match(html, /data-node-id="field-node"/)
  assert.match(html, /保存布局/)
  assert.doesNotMatch(await render({...props, readonly: true}), /data-node-id=|保存布局/)
})

test('changing views hides the previous layout while loading or recovering from an error', async () => {
  const nodes = [{ type: 'field', label: '上个视图的字段' }]
  const loading = await render({ nodes, selectedId: list.id, loading: true })
  assert.match(loading, /正在读取视图定义/)
  assert.doesNotMatch(loading, /上个视图的字段/)
  const error = await render({ nodes, error: '视图文件已移动' })
  assert.match(error, /role="alert"/)
  assert.match(error, /视图文件已移动/)
  assert.match(error, /重试/)
  assert.doesNotMatch(error, /上个视图的字段/)
})
