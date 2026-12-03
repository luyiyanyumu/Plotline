// Offline browser regression: real SCM components, intercepted Git HTTP only.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

const root = path.dirname(fileURLToPath(import.meta.url))
const authOnly = process.env.GIT_AUTH_ONLY === '1'
const output = path.resolve(process.argv[2] || path.join(root, '../.tmp/scm-loading'))
await fs.mkdir(output, { recursive: true })
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done }); return { promise, resolve } }
const firstCatalogue = deferred(), calls = [], checks = [], errors = [], unexpected = []
if (authOnly) firstCatalogue.resolve()
const connectionBodies = []
let browser, vite, page, failure, firstCatalogueCompleted = false, nextStatus = null
let repo = { is_repo: true, branch: 'main', head_sha: 'fixture-main', remote: 'origin', dirty: false, changes: [{ path: 'src/example.py', status: 'M' }] }
let branches = [{ name: 'main', merged: true }]
try {
  console.log('Starting isolated SCM fixture')
  vite = await createServer({ configFile: false, root, plugins: [vue()], cacheDir: path.join(root, 'node_modules/.vite-scm-loading-fixture'), server: { host: '127.0.0.1', port: 0 }, optimizeDeps: { noDiscovery: true, include: ['vue'] }, logLevel: 'warn' })
  await vite.listen()
  const base = `http://127.0.0.1:${vite.httpServer.address().port}`
  console.log('Loading production SCM component')
  const source = await (await fetch(`${base}/src/components/code/SourceControl.vue`, { signal: AbortSignal.timeout(15000), headers: { Connection: 'close' } })).text()
  const vueUrl = source.match(/from "([^"\n]*\/vue\.js[^"\n]*)"/)[1]
  const fixture = `<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><title>SCM loading fixture</title><div id="fixture"></div><script type="module">
import {createApp,h,ref} from '${vueUrl}';import SourceControl from '/src/components/code/SourceControl.vue';import DialogHost from '/src/components/ui/DialogHost.vue';import '/src/style.css';
createApp({setup(){const scm=ref(null);window.gitGlobalErrors=[];window.refreshScm=()=>{scm.value.load();scm.value.load()};return()=>h('main',[h(SourceControl,{ref:scm,projectId:'fixture',beforeWorktreeChange:()=>true,onError:error=>window.gitGlobalErrors.push(error)}),h(DialogHost)])}}).mount('#fixture');
</script><style>html,body,#fixture{margin:0;height:100%}main{height:650px;width:420px;border:1px solid var(--border);margin:24px;background:white}@media(max-width:500px){main{width:calc(100vw - 32px);margin:16px}}</style></html>`
  const module = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
  browser = await (module.default || module).chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true })
  const context = await browser.newContext({ viewport: { width: 1080, height: 780 }, serviceWorkers: 'block' })
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), method = request.method()
    if (url.origin !== base) { unexpected.push(request.url()); return route.abort() }
    if (url.pathname === '/__scm-loading') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: fixture })
    if (!url.pathname.startsWith('/api/')) return route.continue()
    const suffix = url.pathname.replace('/api/v1/code/projects/fixture', '')
    calls.push(`${method} ${suffix}`)
    const reply = body => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) })
    if (method === 'GET' && suffix === '/git') { if (nextStatus) await nextStatus.promise; return reply(repo) }
    if (method === 'GET' && suffix === '/git/branches') {
      if (calls.filter(call => call === 'GET /git/branches').length === 1) { await firstCatalogue.promise; firstCatalogueCompleted = true }
      return reply({ branches, remote_branches: [] })
    }
    if (method === 'POST' && suffix === '/git/branch') {
      const payload = request.postDataJSON(); assert.equal(payload.action, 'create'); assert.equal(payload.name, 'feature/fast-scm')
      branches = [...branches, { name: payload.name, merged: true }]; repo = { ...repo, branch: payload.name, head_sha: 'fixture-feature' }
      return reply({ ok: true, ...repo })
    }
    if (method === 'POST' && suffix === '/git/commit') { repo = { ...repo, changes: [], dirty: false }; return reply({ ok: true, ...repo }) }
    if (method === 'POST' && suffix === '/git/action') return reply({ ok: false, error_code: 'git_authentication', message: 'Git 连接认证失败。', output: 'fatal: Authentication failed for https://example.invalid/repository.git' })
    if (method === 'POST' && suffix === '/git/connection') {
      const body = request.postDataJSON(); connectionBodies.push(body)
      return reply(body.interactive ? { ok: true, message: '远程读取权限已验证。', interactive_supported: true } : { ok: false, error_code: 'git_authentication', message: '连接仍需要认证。', interactive_supported: true })
    }
    unexpected.push(`${method} ${suffix}`); return route.fulfill({ status: 501, body: '{}' })
  })
  page = await context.newPage(); page.setDefaultTimeout(authOnly ? 30000 : 10000)
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(`${base}/__scm-loading`, { waitUntil: 'commit' })
  if (!authOnly) {
  await page.locator('.changes li').waitFor()
  assert.equal(firstCatalogueCompleted, false)
  assert.equal(await page.getByRole('combobox', { name: '切换分支' }).inputValue(), 'main')
  await page.screenshot({ path: path.join(output, 'status-before-branches.png') })
  checks.push('status, changed files and current branch appear while the branch catalogue is still pending')
  firstCatalogue.resolve()
  await page.waitForFunction(() => !document.querySelector('[aria-label="刷新面板"]').disabled)
  assert.deepEqual(calls, ['GET /git', 'GET /git/branches'])
  await page.getByRole('button', { name: '管理分支', exact: true }).click()
  const manager = page.getByRole('dialog', { name: '分支管理', exact: true })
  await manager.getByRole('button', { name: '新建分支', exact: true }).click()
  await manager.getByLabel('分支名称', { exact: true }).fill('feature/fast-scm')
  const beforeBranch = calls.length
  await manager.locator('button[type="submit"]').click()
  await manager.getByText('新建分支完成', { exact: true }).waitFor()
  await page.waitForFunction(() => document.querySelector('.branch-list')?.getAttribute('aria-busy') === 'false')
  assert.deepEqual(calls.slice(beforeBranch), ['POST /git/branch', 'GET /git/branches'])
  await manager.getByRole('button', { name: '关闭分支管理' }).click()
  assert.equal(await page.getByRole('combobox', { name: '切换分支' }).inputValue(), 'feature/fast-scm')
  checks.push('creating a branch performs one catalogue read; parent receives the result without duplicate requests')
  nextStatus = deferred(); const beforeRefresh = calls.length
  await page.evaluate(() => window.refreshScm())
  await page.waitForFunction(() => document.querySelector('[aria-label="刷新面板"]').disabled)
  assert.equal(await page.locator('.changes li').count(), 1)
  nextStatus.resolve()
  await page.waitForFunction(() => !document.querySelector('[aria-label="刷新面板"]').disabled)
  assert.deepEqual(calls.slice(beforeRefresh).sort(), ['GET /git', 'GET /git/branches'])
  nextStatus = null
  checks.push('concurrent refreshes share one pair of reads and preserve the visible file list')
  const beforeCommit = calls.length
  await page.getByRole('textbox', { name: 'Git 提交信息' }).fill('save fixture')
  await page.getByRole('button', { name: '提交', exact: true }).click()
  await page.getByText('工作区干净', { exact: true }).waitFor()
  assert.deepEqual(calls.slice(beforeCommit), ['POST /git/commit'])
  checks.push('commit immediately displays its returned clean state without follow-up reads')
  } else {
    await page.locator('.scm .branchbar').waitFor()
    await page.waitForFunction(() => !document.querySelector('[aria-label="刷新面板"]').disabled)
    console.log('Checking isolated Git authentication recovery')
  }
  const beforeAuth = calls.length
  await page.getByRole('button', { name: '拉取元数据', exact: true }).click()
  await page.locator('.note.is-error').waitFor()
  assert.equal(await page.getByRole('button', { name: '登录并检查', exact: true }).count(), 0)
  assert.equal(connectionBodies.length, 0); assert.deepEqual(await page.evaluate(() => window.gitGlobalErrors), [])
  await page.getByRole('button', { name: '检查连接', exact: true }).click()
  await page.getByRole('button', { name: '登录并检查', exact: true }).waitFor()
  await page.setViewportSize({ width: 390, height: 780 })
  const card = await page.locator('.git-connection-recovery').boundingBox()
  assert.ok(card.x >= 0 && card.x + card.width <= 390)
  await page.screenshot({ path: path.join(output, 'git-auth-recovery-mobile.png') })
  await page.getByRole('button', { name: '登录并检查', exact: true }).click()
  await page.locator('.note:not(.is-error)').filter({ hasText: '远程读取权限已验证' }).waitFor()
  assert.equal(await page.getByRole('button', { name: '打开项目终端', exact: true }).count(), 1)
  assert.equal(await page.getByRole('button', { name: '登录并检查', exact: true }).count(), 1)
  assert.match(await page.locator('.note:not(.is-error)').textContent(), /读取成功不代表推送权限/)
  await page.screenshot({ path: path.join(output, 'git-read-success-mobile.png') })
  assert.deepEqual(connectionBodies, [{ interactive: false }, { interactive: true }])
  assert.deepEqual(calls.slice(beforeAuth), ['POST /git/action', 'POST /git/connection', 'POST /git/connection'])
  checks.push('authentication failure stays local; supported login is offered only after checking, fits 390px and never replays the operation')
  await page.getByRole('button', { name: '推送', exact: true }).click()
  const confirmation = page.locator('.app-dialog[open]')
  await confirmation.getByRole('button', { name: '推送分支', exact: true }).click()
  await confirmation.locator('.dialog-error').waitFor()
  assert.equal(await page.locator('.scm > .note').count(), 0)
  await confirmation.getByRole('button', { name: '取消', exact: true }).click()
  await page.locator('.scm > .note.is-error').waitFor()
  assert.deepEqual(await page.evaluate(() => window.gitGlobalErrors), [])
  checks.push('failed confirmation owns its error until dismissed, then SCM exposes recovery without a global banner')
  assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
} catch (error) {
  failure = error.stack || String(error)
  console.error(failure)
  await page?.screenshot({ path: path.join(output, 'failure.png') }).catch(() => {})
} finally {
  firstCatalogue.resolve(); nextStatus?.resolve()
  await browser?.close(); vite?.httpServer?.closeAllConnections(); await vite?.close()
  const report = { ok: !failure, finishedAt: new Date().toISOString(), scenario: authOnly ? 'git-auth-recovery' : 'scm-loading-and-auth', checks, calls, connectionBodies, errors, unexpected, failure }
  await fs.writeFile(path.join(output, 'report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify(report, null, 2))
  if (failure) process.exitCode = 1
}
