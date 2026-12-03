import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import path from 'node:path'

// Run against the workbench frontend. Browser routes supply an in-memory project.
const playwright = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
const { chromium } = playwright.default || playwright
const base = process.argv[2] || 'http://127.0.0.1:5175'
const screenshots = process.argv[3]
const documentPath = process.argv[4]
const sectionHeading = process.argv[5]
const nextHeading = process.argv[6]
const project = { id: 'markdown-preview', name: '文档预览', root_path: 'E:/fixture/docs', available: true }
const session = { id: 'markdown-session', code_project_id: project.id, model: 'offline', permission_mode: 'read-only', busy: false }
const readme = '同步说明.md'
const code = 'example.js'
const sources = [
  { path: readme, lang: 'markdown', text: '# 文件同步\n\n## 监听与定时扫描\n\n**事件监听**发现变化，再由定时扫描补漏。\n\n- 监听目录变化\n- 定时扫描比对\n\n```text\nReadDirectoryChangesW / inotify\n```\n\n| 平台 | 监听方式 |\n| --- | --- |\n| Linux | inotify |\n' },
  { path: code, lang: 'javascript', text: 'export const interval = 10;\n' },
]
if (documentPath) sources.push({ path: path.basename(documentPath), lang: 'markdown', text: await readFile(documentPath, 'utf8') })
const files = sources.map(file => ({
  ...file, name: file.path, editable: true, sha1: 'fixture-' + file.lang,
  uri: 'file:///' + project.root_path + '/' + file.path,
  total_lines: file.text.split('\n').length, size: Buffer.byteLength(file.text),
}))
const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true })
let page
const errors = []
try {
  const context = await browser.newContext({ viewport: { width: 1600, height: 940 }, serviceWorkers: 'block' })
  await context.addInitScript(() => {
    localStorage.setItem('code-agent:view', 'code')
    localStorage.setItem('code-agent:nav-collapsed', 'true')
    localStorage.setItem('code-agent-active-project-v2:preview-user', 'markdown-preview')
    const NativeSocket = window.WebSocket
    window.WebSocket = class FixtureSocket extends EventTarget {
      static OPEN = 1
      readyState = 0
      constructor(url, protocols) {
        super()
        if (!new URL(url, location.href).pathname.startsWith('/api/')) return new NativeSocket(url, protocols)
      }
      close() { this.readyState = 3 }
      send() {}
    }
  })
  const unexpected = []
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), endpoint = url.pathname
    if (url.origin !== new URL(base).origin) {
      unexpected.push('external ' + url.origin)
      return route.abort()
    }
    if (!endpoint.startsWith('/api/') && endpoint !== '/healthz') return route.continue()
    const json = data => route.fulfill({ json: data })
    if (endpoint === '/api/v1/code/projects/' + project.id + '/session' && request.method() === 'POST') return json(session)
    if (endpoint === '/api/v1/code/projects/' + project.id + '/lsp/documentation-prewarm' && request.method() === 'POST') return json({ items: [] })
    if (request.method() !== 'GET') {
      unexpected.push(request.method() + ' ' + endpoint)
      return route.fulfill({ status: 403 })
    }
    if (endpoint === '/healthz') return json({ ok: true })
    if (endpoint === '/api/v1/auth/me') return json({ id: 'preview-user', username: 'fixture', role: 'admin' })
    if (endpoint === '/api/v1/web') return json({ available: false })
    if (endpoint === '/api/v1/settings/model') return json({ provider: 'offline', active_model: 'offline' })
    if (endpoint === '/api/v1/model-profiles') return json([])
    if (endpoint === '/api/v1/code/meta') return json({ templates: [], git_available: false })
    if (endpoint === '/api/v1/code/projects') return json([project])
    if (endpoint === '/api/v1/code/projects/' + project.id) return json(project)
    if (endpoint === '/api/v1/sessions/' + session.id) return json(session)
    const suffix = endpoint.split('/').pop()
    switch (suffix) {
      case 'file': return json(files.find(file => file.path === url.searchParams.get('path')))
      case 'files':
      case 'tree': return json({ dirs: [], files })
      case 'events': return json([])
      case 'checkpoints': return json({ items: [], busy: false })
      case 'pending': return json({})
      case 'conversations': return json({ conversations: [] })
      case 'agents': return json({ agents: [], limits: {}, lead: { session_id: session.id, role: 'lead', state: 'idle' } })
      case 'lsp': return json({ servers: [] })
      case 'diagnostics': return json({ counts: {}, files: {}, symbols: {}, items: [] })
      default: return route.fulfill({ status: 404, json: { detail: 'No fixture for ' + endpoint } })
    }
  })
  page = await context.newPage()
  page.on('pageerror', error => errors.push(error.message))
  page.setDefaultTimeout(15000)
  await page.goto(base, { waitUntil: 'domcontentloaded', timeout: 45000 })
  const openFile = name => page.locator('.tree .row').filter({ hasText: name }).click()
  const preview = page.getByRole('article', { name: 'Markdown 预览' })
  const button = name => page.locator('.pane').getByRole('button', { name, exact: true })
  const input = page.locator('.pane .monaco-editor:visible [role="textbox"]')
  await openFile(readme)
  await preview.getByRole('heading', { name: '文件同步', level: 1 }).waitFor()
  assert.equal(await preview.locator('strong').innerText(), '事件监听')
  assert.equal(await preview.locator('li').count(), 2)
  assert.equal(await preview.locator('pre code').innerText(), 'ReadDirectoryChangesW / inotify\n')
  assert.equal(await preview.getByRole('cell', { name: 'Linux' }).count(), 1)
  assert.equal(await input.count(), 0)
  if (screenshots) {
    await mkdir(screenshots, { recursive: true })
    await page.screenshot({ path: path.join(screenshots, 'markdown-preview.png') })
  }
  await button('源码').click()
  await input.focus()
  await page.keyboard.press('Control+End')
  await page.keyboard.insertText('\n## 未保存的补充\n')
  await button('预览').click()
  await preview.getByRole('heading', { name: '未保存的补充', level: 2 }).waitFor()
  await page.locator('.editor-tabs .dirty-dot').waitFor()
  await openFile(code)
  await input.waitFor({ state: 'attached' })
  assert.equal(await preview.isVisible(), false)
  assert.equal(await button('预览').isVisible(), false)
  await openFile(readme)
  await preview.getByRole('heading', { name: '未保存的补充' }).waitFor()
  if (documentPath && screenshots) {
    await openFile(path.basename(documentPath))
    await preview.waitFor()
    if (sectionHeading) {
      const heading = preview.getByRole('heading', { name: sectionHeading, exact: true })
      await heading.evaluate(element => element.scrollIntoView({ block: 'start', behavior: 'instant' }))
      await preview.evaluate(element => { element.scrollTop -= 18 })
    }
    const article = await preview.boundingBox()
    const end = nextHeading ? await preview.getByRole('heading', { name: nextHeading, exact: true }).boundingBox() : null
    const height = Math.min(article.height, end ? end.y - article.y - 10 : 610)
    await page.screenshot({ path: path.join(screenshots, 'Plotline-Markdown.png'), clip: { ...article, height } })
  }
  assert.deepEqual(unexpected, [])
  assert.deepEqual(errors, [])
  console.log('PASS: Markdown opens rendered; headings, emphasis, lists, code blocks and tables render. Source edits survive preview and tab changes without saving. JavaScript still opens as code.')
} catch (error) {
  if (page && screenshots) {
    await mkdir(screenshots, { recursive: true })
    await page.screenshot({ path: path.join(screenshots, 'failure.png') }).catch(() => {})
  }
  if (errors.length) console.error(errors)
  throw error
} finally {
  await browser.close()
}
