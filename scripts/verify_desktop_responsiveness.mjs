// Native lifecycle acceptance. Use a dedicated stage root, never an installed app.
// node scripts/verify_desktop_responsiveness.mjs <stage-root> <evidence-dir> [runs=3]
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import net from 'node:net'

assert.ok(process.argv[2] && process.argv[3], 'Provide an isolated stage and evidence directory')
const root = await realpath(resolve(process.argv[2])), out = resolve(process.argv[3])
assert.ok(root.toLowerCase().includes('native-hang-acceptance'), 'Refusing a root not explicitly staged for this test')
const runs = Number(process.argv[4] || 3)
assert.ok(Number.isInteger(runs) && runs >= 1 && runs <= 5)
await mkdir(out, { recursive: true })
const pw = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
const { chromium } = pw.default || pw
const delay = ms => new Promise(done => setTimeout(done, ms))
async function bounded(promise, ms, label) {
  let timer
  try { return await Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(Error(`Timed out: ${label}`)), ms) })]) }
  finally { clearTimeout(timer) }
}
async function wait(fn, label, timeout = 15000) {
  const end = performance.now() + timeout
  while (performance.now() < end) { const value = await fn(); if (value) return value; await delay(100) }
  throw Error(`Timed out: ${label}`)
}
async function freePort() {
  return new Promise((done, reject) => {
    const server = net.createServer(); server.once('error', reject)
    server.listen(0, '127.0.0.1', () => { const port = server.address().port; server.close(() => done(port)) })
  })
}
async function listening(port) {
  return new Promise(done => {
    const socket = net.connect({ port, host: '127.0.0.1' }); let settled = false
    const finish = value => { if (settled) return; settled = true; socket.destroy(); done(value) }
    socket.once('connect', () => finish(true)); socket.once('error', () => finish(false)); socket.setTimeout(500, () => finish(true))
  })
}
function gone(pid) { if (!pid) return true; try { process.kill(pid, 0); return false } catch (error) { if (error.code === 'ESRCH') return true; throw error } }
function environment(home, backend, frontend) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^(?:CODE_AGENT_|CH_AGENT_|OPENAI_|DEEPSEEK_|ANTHROPIC_|PYTHON|VIRTUAL_ENV|NODE_PATH|NODE_OPTIONS|JAVA_HOME|JDK_HOME|JDK_JAVA_OPTIONS|JAVA_TOOL_OPTIONS|_JAVA_OPTIONS|npm_)/i.test(name)))
  return Object.assign(env, {
    PATH: [join(process.env.SystemRoot, 'System32'), process.env.SystemRoot, join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0')].join(';'),
    CODE_AGENT_HOME: home, CODE_AGENT_PROVIDER: 'offline', CODE_AGENT_AUTH_ENABLED: 'false', PYTHONDONTWRITEBYTECODE: '1',
    CODE_AGENT_LAUNCHER_BACKEND_PORT: String(backend), CODE_AGENT_LAUNCHER_FRONTEND_PORT: String(frontend),
  })
}
async function rpc(page, method, params = {}) {
  // The outer deadline also catches a frozen renderer whose own timer cannot run.
  return bounded(page.evaluate(({ method, params }) => new Promise((done, reject) => {
    const id = `responsiveness-${Date.now()}-${Math.random()}`
    const finish = event => { const value = event.data; if (value?.channel !== 'code-agent-desktop' || value.id !== id) return; clearTimeout(timer); window.chrome.webview.removeEventListener('message', finish); value.ok ? done(value.result) : reject(Error(value.error)) }
    const timer = setTimeout(() => { window.chrome.webview.removeEventListener('message', finish); reject(Error(`Native ${method} timed out`)) }, 5000)
    window.chrome.webview.addEventListener('message', finish)
    window.chrome.webview.postMessage({ channel: 'code-agent-desktop', id, method, params })
  }), { method, params }), 7000, `renderer/native ${method}`)
}

const report = { passed: false, root, out, runs, scope: 'Native startup, caption operations, single-instance activation and normal shutdown. No user project, language SDK or model request.', samples: [] }
report.executableSha256 = createHash('sha256').update(await readFile(join(root, 'Code-agent.exe'))).digest('hex')
try {
  for (let run = 1; run <= runs; run++) {
    const directory = join(out, `run-${run}`); await mkdir(directory, { recursive: true })
    const ports = { backend: await freePort(), frontend: await freePort(), diagnostics: await freePort() }
    const diagnostics = join(directory, 'native.json'), env = environment(join(directory, 'user-data'), ports.backend, ports.frontend)
    const sample = { run, ports, passed: false, operations: [], errors: [], prompts: [] }; report.samples.push(sample)
    let app, exited, browser, page, closeSent = false
    const readState = async () => { try { return JSON.parse((await readFile(diagnostics, 'utf8')).replace(/^\uFEFF/, '')) } catch (error) { if (error.code === 'ENOENT' || error instanceof SyntaxError) return null; throw error } }
    const close = async () => {
      if (!app || app.exitCode !== null) return
      closeSent = true
      if (page && !page.isClosed()) await bounded(page.evaluate(() => window.chrome.webview.postMessage({ channel: 'code-agent-desktop', id: 'responsiveness-close', method: 'exit', params: {} })), 5000, 'request normal close').catch(() => {})
      return bounded(exited, 110000, 'normal native exit')
    }
    try {
      const started = performance.now()
      app = spawn(join(root, 'Code-agent.exe'), ['--diagnostics-file', diagnostics, '--diagnostics-port', String(ports.diagnostics), '--diagnostics-exit-after-ms', '120000'], { cwd: directory, env, windowsHide: true, stdio: 'ignore' })
      exited = new Promise((done, reject) => { app.once('exit', (code, signal) => done({ code, signal, at: performance.now() })); app.once('error', reject) })
      exited.catch(() => {})
      sample.nativePid = app.pid
      const ready = await wait(async () => {
        if (app.exitCode !== null) throw Error(`Native exited before ready: ${app.exitCode}`)
        const state = await readState(); if (state?.state === 'failed') throw Error(state.error)
        return state?.state === 'ready' ? state : null
      }, 'native startup', 90000)
      sample.startupMilliseconds = Math.round(performance.now() - started); sample.controllerPid = ready.controllerPid
      assert.equal(ready.pid, app.pid); assert.equal(ready.windowEnabled, true); assert.equal(ready.integratedWorkbench, true)
      browser = await chromium.connectOverCDP(`http://127.0.0.1:${ports.diagnostics}`)
      page = await wait(() => browser.contexts().flatMap(context => context.pages()).find(candidate => candidate.url().startsWith(`http://127.0.0.1:${ports.frontend}/`)), 'embedded workbench')
      page.on('pageerror', error => sample.errors.push(error.message))
      page.on('request', request => { if (request.method() === 'POST' && new URL(request.url()).pathname.endsWith('/prompt')) sample.prompts.push('http') })
      page.on('websocket', socket => socket.on('framesent', frame => { try { if (JSON.parse(String(frame.payload)).type === 'prompt') sample.prompts.push('ws') } catch {} }))
      await page.getByRole('group', { name: '窗口控制', exact: true }).waitFor({ timeout: 15000 })
      await wait(async () => (await rpc(page, 'window-state')).integratedFrame, 'caption handshake')
      const initial = await rpc(page, 'window-state')
      for (let index = 0; index < 10; index++) {
        const before = performance.now()
        await rpc(page, 'window-toggle-maximize')
        assert.equal((await rpc(page, 'window-state')).maximized, !initial.maximized)
        await rpc(page, 'window-toggle-maximize')
        const state = await rpc(page, 'window-state'); assert.equal(state.maximized, initial.maximized)
        for (const key of ['x', 'y', 'width', 'height']) assert.ok(Math.abs(state.bounds[key] - initial.bounds[key]) <= 2, `restore ${key}`)
        sample.operations.push({ kind: 'maximize-restore', milliseconds: Math.round(performance.now() - before) })
      }
      await rpc(page, 'window-minimize'); assert.equal((await rpc(page, 'window-state')).minimized, true)
      const secondary = spawn(join(root, 'Code-agent.exe'), [], { cwd: directory, env, windowsHide: true, stdio: 'ignore' })
      const secondExit = await bounded(new Promise((done, reject) => { secondary.once('exit', code => done(code)); secondary.once('error', reject) }), 10000, 'single-instance activation')
      assert.equal(secondExit, 0)
      await wait(async () => !(await rpc(page, 'window-state')).minimized, 'restore on second launch')
      assert.equal((await readState()).pid, app.pid); assert.equal((await readState()).controllerPid, sample.controllerPid)
      const status = await rpc(page, 'status')
      sample.services = status.services.map(({ id, pid, state }) => ({ id, pid, state }))
      assert.ok(sample.services.length >= 2 && sample.services.every(service => service.state === 'healthy' && service.pid > 0))
      assert.deepEqual(sample.errors, []); assert.deepEqual(sample.prompts, [])
      await page.screenshot({ path: join(directory, 'native-window.png') })
      assert.ok(performance.now() - started < 110000, 'Request close before the diagnostic auto-exit deadline')
      const closing = performance.now(), result = await close()
      sample.closeMilliseconds = Math.round(result.at - closing)
      assert.equal(result.code, 0); assert.equal(result.signal, null); assert.equal(closeSent, true)
      await wait(async () => (await readState())?.state === 'closed', 'true closed diagnostic')
      await wait(() => gone(app.pid) && gone(sample.controllerPid) && sample.services.every(service => gone(service.pid)), 'owned process cleanup')
      await wait(async () => !(await listening(ports.backend)) && !(await listening(ports.frontend)) && !(await listening(ports.diagnostics)), 'owned ports released')
      const lifecycle = await readFile(join(directory, 'user-data', 'logs', 'native-lifecycle.log'), 'utf8')
      assert.ok(lifecycle.includes('webview-initialized'), 'Production lifecycle logging records WebView startup')
      assert.ok(lifecycle.includes('webview-dispose-complete'), 'Production lifecycle logging records completed disposal')
      assert.ok(!lifecycle.includes('ui-heartbeat-stalled'), 'UI heartbeat must stay responsive during startup, window operations and shutdown')
      sample.lifecycleHeartbeatStalls = 0
      sample.passed = true
      console.log(JSON.stringify({ run, passed: true, startupMilliseconds: sample.startupMilliseconds, closeMilliseconds: sample.closeMilliseconds, maximizeRestorePairs: sample.operations.length }))
    } catch (error) { sample.failure = error.stack || String(error); throw error }
    finally {
      if (app?.exitCode === null) await close().catch(error => { sample.cleanupFailure = error.message })
      if (browser) await browser.close().catch(() => {})
      sample.remainingListeners = Object.fromEntries(await Promise.all(Object.entries(ports).map(async ([name, port]) => [name, await listening(port)])))
      if (Object.values(sample.remainingListeners).some(Boolean)) { sample.passed = false; report.passed = false }
      await writeFile(join(directory, 'report.json'), JSON.stringify(sample, null, 2))
    }
  }
  report.passed = report.samples.every(sample => sample.passed)
} catch (error) { report.failure = error.stack || String(error) }
finally {
  await writeFile(join(out, 'report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify({ passed: report.passed, runs: report.samples.length, out, failure: report.failure }))
  if (!report.passed) process.exitCode = 1
}
