// Isolated real WebView2 system-menu / native status RPC reproduction.
// node scripts/verify_desktop_system_menu.mjs <native-hang-acceptance-stage> <evidence-dir>
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import net from 'node:net'

const root = await realpath(resolve(process.argv[2])), out = resolve(process.argv[3])
assert.ok(root.toLowerCase().includes('native-hang-acceptance'), 'Dedicated stage required')
await mkdir(out, { recursive: true })
const pause = ms => new Promise(done => setTimeout(done, ms))
async function bounded(promise, milliseconds, label) { let timer; try { return await Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(Error(`Timed out: ${label}`)), milliseconds) })]) } finally { clearTimeout(timer) } }
async function wait(fn, label, milliseconds = 15000) { const end = performance.now() + milliseconds; while (performance.now() < end) { const value = await fn(); if (value) return value; await pause(100) } throw Error(`Timed out: ${label}`) }
async function port() { return new Promise((done, reject) => { const server = net.createServer(); server.once('error', reject); server.listen(0, '127.0.0.1', () => { const value = server.address().port; server.close(() => done(value)) }) }) }
function gone(pid) { if (!pid) return true; try { process.kill(pid, 0); return false } catch (error) { if (error.code === 'ESRCH') return true; throw error } }
const ports = { backend: await port(), frontend: await port(), diagnostics: await port() }
const diagnostics = join(out, 'native.json'), readState = async () => { try { return JSON.parse((await readFile(diagnostics, 'utf8')).replace(/^\uFEFF/, '')) } catch (error) { if (error.code === 'ENOENT' || error instanceof SyntaxError) return null; throw error } }
const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^(?:CODE_AGENT_|CH_AGENT_|OPENAI_|DEEPSEEK_|ANTHROPIC_|PYTHON|VIRTUAL_ENV|NODE_PATH|NODE_OPTIONS|JAVA_HOME|JDK_HOME|JDK_JAVA_OPTIONS|JAVA_TOOL_OPTIONS|_JAVA_OPTIONS|npm_)/i.test(name)))
Object.assign(env, { PATH: [join(process.env.SystemRoot, 'System32'), process.env.SystemRoot, join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0')].join(';'), CODE_AGENT_HOME: join(out, 'user-data'), CODE_AGENT_PROVIDER: 'offline', CODE_AGENT_AUTH_ENABLED: 'false', PYTHONDONTWRITEBYTECODE: '1', CODE_AGENT_LAUNCHER_BACKEND_PORT: String(ports.backend), CODE_AGENT_LAUNCHER_FRONTEND_PORT: String(ports.frontend) })
const report = { root, out, ports, passed: false, reproduced: false, samples: [], rpc: [], actions: [], note: 'Menu mode can pause timers legitimately; heartbeat gaps alone do not establish a hang.' }
report.executableSha256 = createHash('sha256').update(await readFile(join(root, 'Code-agent.exe'))).digest('hex')
let app, exited, browser, page, hwnd
async function save() { await writeFile(join(out, 'report.json'), JSON.stringify(report, null, 2)) }
async function probe(action, extra = []) {
  const child = spawn(resolve('.venv/Scripts/python.exe'), [resolve('scripts/verify_desktop_menu_probe.py'), String(app.pid), String(hwnd), root, action, ...extra], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  let stdout = '', stderr = ''; child.stdout.on('data', value => { stdout += value }); child.stderr.on('data', value => { stderr += value })
  const result = await bounded(new Promise((done, reject) => { child.once('error', reject); child.once('exit', code => code === 0 ? done(JSON.parse(stdout)) : reject(Error(`Probe ${action}: ${stderr}`))) }), action === 'dump' ? 60000 : 10000, `probe ${action}`)
  report.actions.push(result); await save(); return result
}
async function sample(label) { const value = { label, ...await probe('sample') }; report.samples.push(value); await save(); console.log(JSON.stringify(value)); return value }
async function rpc(method) {
  const started = performance.now()
  try {
    const result = await bounded(page.evaluate(method => new Promise((done, reject) => {
      const id = `menu-probe-${Date.now()}-${Math.random()}`
      const receive = event => { if (event.data?.id !== id) return; clearTimeout(timer); window.chrome.webview.removeEventListener('message', receive); event.data.ok ? done(event.data.result) : reject(Error(event.data.error)) }
      const timer = setTimeout(() => { window.chrome.webview.removeEventListener('message', receive); reject(Error('Native RPC deadline')) }, 4000)
      window.chrome.webview.addEventListener('message', receive); window.chrome.webview.postMessage({ channel: 'code-agent-desktop', id, method, params: {} })
    }), method), 6000, `native ${method}`)
    report.rpc.push({ method, success: true, milliseconds: Math.round(performance.now() - started) }); await save(); return result
  } catch (error) { report.rpc.push({ method, success: false, milliseconds: Math.round(performance.now() - started), error: error.message }); await save(); return null }
}
try {
  app = spawn(join(root, 'Code-agent.exe'), ['--diagnostics-file', diagnostics, '--diagnostics-port', String(ports.diagnostics), '--diagnostics-exit-after-ms', '120000'], { cwd: out, env, windowsHide: true, stdio: 'ignore' })
  report.nativePid = app.pid
  exited = new Promise((done, reject) => { app.once('error', reject); app.once('exit', (code, signal) => done({ code, signal, at: performance.now() })) }); exited.catch(() => {})
  await save()
  const ready = await wait(async () => { if (app.exitCode !== null) throw Error('Exited before ready'); const state = await readState(); if (state?.state === 'failed') throw Error(state.error); return state?.state === 'ready' ? state : null }, 'startup', 90000)
  report.controllerPid = ready.controllerPid; hwnd = ready.windowHandle; report.windowHandle = hwnd
  const pw = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
  browser = await (pw.default || pw).chromium.connectOverCDP(`http://127.0.0.1:${ports.diagnostics}`)
  page = await wait(() => browser.contexts().flatMap(context => context.pages()).find(candidate => candidate.url().startsWith(`http://127.0.0.1:${ports.frontend}/`)), 'production workbench')
  const status = await rpc('status'); assert.ok(status)
  report.services = status.services.map(({ id, pid, state }) => ({ id, pid, state }))
  await sample('baseline')
  await probe('menu'); await pause(500)
  const opened = await sample('menu-open-before-explicit-status')
  report.menuModeObserved = !!(opened.flags & 0x4)
  assert.ok(report.menuModeObserved, 'Native system menu mode must actually be active for this scenario')
  report.scenarioValid = true
  const first = await rpc('status')
  await sample('menu-after-status')
  // Match the production polling period, retaining the real page's own poll.
  await pause(15000)
  const second = await rpc('status')
  const held = await sample('menu-after-15s-status')
  await probe('deactivate'); await probe('cancel'); await pause(1000)
  const afterCancel = await sample('after-deactivate-and-cancel')
  const recovered = await rpc('window-state')
  report.reproduced = (!first || !second || !recovered) && (held.cpuSeconds >= 1.8 || afterCancel.cpuSeconds >= 1.8)
  if (report.reproduced) {
    await probe('dump', ['--out', join(out, 'fixture-hang.dmp')])
  } else {
    await pause(30000)
    const idle = await sample('idle-after-menu')
    assert.equal(idle.hung, false, 'Idle window must not be marked hung')
    assert.equal(idle.nullResponsive, true, 'Idle window must process WM_NULL within one second')
    assert.equal(idle.flags & 0xC, 0, 'Idle window must have left system menu mode')
  }
  assert.ok(first, 'First status RPC must succeed during the system menu')
  assert.ok(second, 'Second status RPC must succeed during the system menu')
  assert.ok(recovered, 'Native window must respond after menu cancellation')
  assert.equal(afterCancel.hung, false, 'Window must not be hung after cancellation')
  assert.equal(afterCancel.nullResponsive, true, 'Window must process WM_NULL after cancellation')
  assert.equal(afterCancel.flags & 0xC, 0, 'Cancellation must leave system menu mode')
  report.passed = !report.reproduced
} catch (error) { report.failure = error.stack || String(error) }
finally {
  if (app && app.exitCode === null && hwnd) {
    await probe('cancel').catch(error => { report.cancelError = error.message })
    await rpc('exit').catch(() => {})
    await probe('close').catch(error => { report.closePostError = error.message })
    try { const start = performance.now(); report.close = await bounded(exited, 20000, 'normal fixture close'); report.closeWaitMilliseconds = Math.round(performance.now() - start) }
    catch (error) { report.closeError = error.message; report.requiresOwnedFixtureCleanup = true }
  }
  if (browser) await browser.close().catch(() => {})
  report.remaining = { native: !gone(app?.pid), controller: !gone(report.controllerPid), services: (report.services || []).filter(service => !gone(service.pid)) }
  if (app && app.exitCode !== 0) { report.passed = false; report.failure ||= `Native process did not close normally: exitCode=${app.exitCode}` }
  try { const log = await readFile(join(out, 'user-data/logs/native-lifecycle.log'), 'utf8'); report.heartbeatEvents = log.split(/\r?\n/).filter(line => line.includes('ui-heartbeat-')) } catch {}
  if (report.remaining.native || report.remaining.controller || report.remaining.services.length) report.passed = false
  await save(); console.log(JSON.stringify({ passed: report.passed, reproduced: report.reproduced, out, failure: report.failure, remaining: report.remaining }))
  if (!report.passed) process.exitCode = 1
}
