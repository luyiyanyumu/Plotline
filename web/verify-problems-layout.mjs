// Isolated production component with fixture diagnostics. No real project/API/model.
// node web/verify-problems-layout.mjs [--before]
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

const root = path.dirname(fileURLToPath(import.meta.url)), before = process.argv.includes('--before')
const output = path.resolve(root, '../.tmp/problems-layout-20261111')
await fs.mkdir(output, { recursive: true })
const original = before ? await fs.readFile(path.join(output, 'ProblemsPanel.before.vue'), 'utf8') : null
const rows = [
  { path: 'custom_addons/supply_pricing_management/__init__.py', line: 1, column: 3, severity: 2, source: 'Ruff', message: '`models` 已导入但未使用；请考虑移除、添加到 `__all__`，或使用冗余别名 帮助：使用显式重新导出：`models as models`' },
  { path: 'custom_addons/supply_pricing_management/__init__.py', line: 1, severity: 3, source: 'Pyright', message: '“models”未被访问' },
  { path: 'src/' + 'ExtremelyLongPackageNameWithoutSeparators'.repeat(4) + '/Controller.ts', line: 128, column: 8, severity: 2, source: 'TypeScript', message: 'UnresolvedSymbolWithoutAnyWhitespace'.repeat(10) },
  { path: 'src/service/validation.py', line: 42, column: 5, severity: 2, source: 'Pyright', message: '无法将此参数赋值给目标类型。\n预期参数：str\n实际参数：None；请检查调用位置后补齐必填参数。' },
]
let vite, browser
const errors = [], unexpected = [], checks = []
const report = { passed: false, before, checks, errors, unexpected }
try {
  vite = await createServer({ configFile: false, root, plugins: [
    { name: 'original-problems-fixture', enforce: 'pre', load(id) { if (before && id.replaceAll('\\', '/').endsWith('/src/components/code/ProblemsPanel.vue')) return original } }, vue(),
  ], cacheDir: path.join(root, 'node_modules/.vite-problems-fixture'), server: { host: '127.0.0.1', port: 0, strictPort: false, watch: null }, optimizeDeps: { noDiscovery: true, entries: [], include: ['vue'] }, logLevel: 'warn' })
  await vite.listen()
  console.log('Fixture server started')
  const base = `http://127.0.0.1:${vite.httpServer.address().port}`
  const component = await (await fetch(`${base}/src/components/code/ProblemsPanel.vue`)).text()
  console.log('Component compiled')
  const vuePath = component.match(/from ["']([^"']*vue\.js[^"']*)["']/)?.[1]
  assert.ok(vuePath, 'Vite must transform the actual Vue component')
  console.log('Loading browser library')
  const loaded = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
  const { chromium } = loaded.default || loaded
  browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 }, serviceWorkers: 'block' })
  page.setDefaultTimeout(10000)
  page.on('pageerror', error => errors.push(error.message))
  const fixture = `<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8"><style>html,body{margin:0;padding:0}#fixture{display:flex;flex-direction:column;width:1360px;height:900px;margin:20px;border:1px solid var(--border)}.fixture-heading{padding:10px 14px;border-bottom:1px solid var(--border)}</style></head><body><main id="app"></main><script type="module">import{createApp,h}from'${vuePath}';import Panel from'/src/components/code/ProblemsPanel.vue';import'/src/style.css';window.opened=[];createApp({render:()=>h('section',{id:'fixture'},[h('header',{class:'fixture-heading'},'问题 · 诊断布局验收'),h(Panel,{projectId:'fixture',visible:true,onOpenFile:event=>window.opened.push(event)})])}).mount('#app')</script></body></html>`
  await page.route('**/*', route => {
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== base) { unexpected.push(request.url()); return route.abort() }
    if (url.pathname === '/__problems-fixture') return route.fulfill({ contentType: 'text/html', body: fixture })
    if (url.pathname === '/api/v1/code/projects/fixture/diagnostics' && request.method() === 'GET') return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: rows, total: rows.length }) })
    if (url.pathname.startsWith('/api/')) { unexpected.push(request.method() + ' ' + url.pathname); return route.abort() }
    return route.continue()
  })
  await page.goto(base + '/__problems-fixture')
  await page.locator('.problem-row').nth(3).waitFor()
  async function measure(width, scale) {
    await page.evaluate(({ width, scale }) => { const fixture = document.querySelector('#fixture'); fixture.style.width = width + 'px'; fixture.style.zoom = String(scale) }, { width, scale })
    await page.waitForTimeout(80)
    return page.locator('.problem-list').evaluate(list => {
      const rect = item => ({ x: item.x, y: item.y, left: item.left, top: item.top, right: item.right, bottom: item.bottom, width: item.width, height: item.height })
      const textRects = element => { const range = document.createRange(); range.selectNodeContents(element); return [...range.getClientRects()].filter(r => r.width && r.height).map(rect) }
      const overlaps = (a, b) => a.left < b.right - 0.5 && a.right > b.left + 0.5 && a.top < b.bottom - 0.5 && a.bottom > b.top + 0.5
      return { list: { width: list.clientWidth, scrollWidth: list.scrollWidth }, rows: [...list.querySelectorAll('.problem-row')].map(row => {
        const message = row.querySelector('.message'), location = row.querySelector('small'), m = textRects(message), l = textRects(location), box = rect(row.getBoundingClientRect())
        return { box, message: rect(message.getBoundingClientRect()), location: rect(location.getBoundingClientRect()), messageRects: m, locationRects: l,
          overlap: m.some(a => l.some(b => overlaps(a, b))), overflow: [...m, ...l].some(r => r.left < box.left - 1 || r.right > box.right + 1), scrollWidth: row.scrollWidth, width: row.clientWidth }
      }) }
    })
  }
  if (before) {
    const layout = await measure(1360, 1)
    report.beforeLayout = layout
    assert.ok(layout.rows.some(row => row.overlap), 'Reproduce the diagnostic/path overlap before changing layout')
    await page.screenshot({ path: path.join(output, 'before-1360.png'), fullPage: true })
    checks.push('Original component and global CSS reproduce actual text Range overlap')
  } else {
    report.layouts = []
    for (const width of [1360, 900, 620, 380, 320]) for (const scale of [1, 1.25, 1.5]) {
      const layout = await measure(width, scale)
      for (const row of layout.rows) {
        assert.equal(row.overlap, false, `${width}x${scale}: text glyph rectangles must not overlap`)
        assert.equal(row.overflow, false, `${width}x${scale}: text stays inside its row`)
        assert.ok(row.scrollWidth <= row.width + 1, `${width}x${scale}: row must not scroll horizontally`)
        if (width >= 900) assert.ok(row.location.left >= row.message.right - 1, 'Wide location remains beside the message')
        else {
          assert.ok(row.location.top >= row.message.bottom - 1, 'Narrow location moves below all message lines')
          assert.ok(Math.abs(row.location.left - row.message.left) <= 1, 'Narrow location aligns to the message')
        }
      }
      assert.ok(layout.list.scrollWidth <= layout.list.width + 1, `${width}x${scale}: list does not overflow`)
      report.layouts.push({ width, scale, ...layout })
      if (scale === 1) await page.screenshot({ path: path.join(output, `after-${width}.png`), fullPage: true })
      checks.push(`${width}px panel at ${scale * 100}% scale: no overlap/overflow and intended metadata position`)
    }
    await measure(900, 1)
    const target = page.locator('.problem-row').filter({ hasText: '已导入但未使用' })
    await target.click()
    await target.focus(); await page.keyboard.press('Enter')
    const opened = await page.evaluate(() => window.opened)
    assert.deepEqual(opened, Array.from({ length: 2 }, () => ({ path: rows[0].path, line: 1, column: 3 })))
    await page.getByRole('textbox', { name: '筛选诊断' }).fill('未被访问')
    assert.equal(await page.locator('.problem-row').count(), 1)
    await page.getByRole('textbox', { name: '筛选诊断' }).fill('')
    await page.getByRole('combobox', { name: '诊断级别' }).selectOption('3')
    await page.waitForFunction(() => document.querySelectorAll('.problem-row').length === 1)
    assert.match(await page.locator('.problem-row').innerText(), /未被访问/)
    checks.push('Click and Enter preserve file/line/column; message and severity filters remain usable')
  }
  assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
  report.passed = true
} catch (error) { report.failure = error.stack || String(error); console.error(report.failure); process.exitCode = 1 }
finally {
  if (browser) await browser.close()
  if (vite) await vite.close()
  await fs.writeFile(path.join(output, before ? 'before-report.json' : 'report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify({ passed: report.passed, before, checks: checks.length, output, failure: report.failure }))
}
