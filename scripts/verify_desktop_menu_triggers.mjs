// Bounded, isolated menu-entry matrix. No global keyboard/mouse injection.
// node scripts/verify_desktop_menu_triggers.mjs <native-hang-acceptance-stage> <out>
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import net from 'node:net'

const root = await realpath(resolve(process.argv[2])), out = resolve(process.argv[3])
const expectWebMenubar = process.argv.includes('--expect-web-menubar')
const visibleFixture = process.argv.includes('--visible-fixture')
const mouseProbeOnly = process.argv.includes('--mouse-probe-only')
const mouseBaselineArg = process.argv.find(value => value.startsWith('--mouse-baseline='))
const mouseBaseline = mouseBaselineArg ? JSON.parse(await readFile(resolve(mouseBaselineArg.slice('--mouse-baseline='.length)), 'utf8')) : null
assert.ok(root.toLowerCase().includes('native-hang-acceptance'))
await mkdir(out, { recursive: true })
const pause = ms => new Promise(done => setTimeout(done, ms)), began = performance.now(), overallLimit = 420000
async function bounded(promise, milliseconds, label) { let timer; try { return await Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(Error(`Timed out: ${label}`)), milliseconds) })]) } finally { clearTimeout(timer) } }
async function wait(fn, label, milliseconds = 15000) { const end = performance.now() + milliseconds; while (performance.now() < end) { const value = await fn(); if (value) return value; await pause(100) } throw Error(`Timed out: ${label}`) }
async function port() { return new Promise((done, reject) => { const server = net.createServer(); server.once('error', reject); server.listen(0, '127.0.0.1', () => { const value = server.address().port; server.close(() => done(value)) }) }) }
function gone(pid) { if (!pid) return true; try { process.kill(pid, 0); return false } catch (error) { if (error.code === 'ESRCH') return true; throw error } }
const ports = { backend: await port(), frontend: await port(), diagnostics: await port() }, diagnostics = join(out, 'native.json')
const readState = async () => { try { return JSON.parse((await readFile(diagnostics, 'utf8')).replace(/^\uFEFF/, '')) } catch (error) { if (error.code === 'ENOENT' || error instanceof SyntaxError) return null; throw error } }
const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^(?:CODE_AGENT_|CH_AGENT_|OPENAI_|DEEPSEEK_|ANTHROPIC_|PYTHON|VIRTUAL_ENV|NODE_PATH|NODE_OPTIONS|JAVA_HOME|JDK_HOME|JDK_JAVA_OPTIONS|JAVA_TOOL_OPTIONS|_JAVA_OPTIONS|npm_)/i.test(name)))
Object.assign(env, { PATH: [join(process.env.SystemRoot, 'System32'), process.env.SystemRoot, join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0')].join(';'), CODE_AGENT_HOME: join(out, 'user-data'), CODE_AGENT_PROVIDER: 'offline', CODE_AGENT_AUTH_ENABLED: 'false', PYTHONDONTWRITEBYTECODE: '1', CODE_AGENT_LAUNCHER_BACKEND_PORT: String(ports.backend), CODE_AGENT_LAUNCHER_FRONTEND_PORT: String(ports.frontend) })
const report = { root, out, ports, startedAt: new Date().toISOString(), passed: false, expectWebMenubar, executableSha256: createHash('sha256').update(await readFile(join(root, 'Code-agent.exe'))).digest('hex'), idle: [], cases: [], rpc: [], actions: [], scope: 'Only fixture HWND receives targeted queue messages; no SendInput or SendKeys. Quiet phase injects no window/key/mouse messages; observe does not send WM_NULL. Status and window-state are background RPC. This does not by itself establish that the entire desktop session had no external input.' }
report.frontendIndexSha256 = createHash('sha256').update(await readFile(join(root, 'web/dist/index.html'))).digest('hex')
report.visibleFixture = visibleFixture
report.mouseProbeOnly = mouseProbeOnly
let app, exited, browser, page, hwnd, phase = 'startup'
async function save() { await writeFile(join(out, 'report.json'), JSON.stringify(report, null, 2)) }
async function probe(action) {
  assert.ok(performance.now() - began < overallLimit, 'Overall test budget exceeded')
  const child = spawn(resolve('.venv/Scripts/python.exe'), [resolve('scripts/verify_desktop_menu_probe.py'), String(app.pid), String(hwnd), root, action], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  let stdout = '', stderr = ''; child.stdout.on('data', value => { stdout += value }); child.stderr.on('data', value => { stderr += value })
  const value = await bounded(new Promise((done, reject) => { child.once('error', reject); child.once('exit', code => code === 0 ? done(JSON.parse(stdout)) : reject(Error(`Probe ${action}: ${stderr}`))) }), 10000, `probe ${action}`)
  const result = { phase, atMilliseconds: Math.round(performance.now() - began), ...value }; report.actions.push(result); await save(); return result
}
async function rpc(method) {
  const started = performance.now()
  try {
    const value = await bounded(page.evaluate(method => new Promise((done, reject) => {
      const id = `trigger-${Date.now()}-${Math.random()}`
      const receive = event => { if (event.data?.id !== id) return; clearTimeout(timer); window.chrome.webview.removeEventListener('message', receive); event.data.ok ? done(event.data.result) : reject(Error(event.data.error)) }
      const timer = setTimeout(() => { window.chrome.webview.removeEventListener('message', receive); reject(Error('Native RPC deadline')) }, 4000)
      window.chrome.webview.addEventListener('message', receive); window.chrome.webview.postMessage({ channel: 'code-agent-desktop', id, method, params: {} })
    }), method), 6000, `native ${method}`)
    report.rpc.push({ phase, method, success: true, milliseconds: Math.round(performance.now() - started) }); await save(); return value
  } catch (error) { report.rpc.push({ phase, method, success: false, error: error.message }); await save(); return null }
}
async function activation() {
  const second = spawn(join(root, 'Code-agent.exe'), [], { cwd: out, env, windowsHide: true, stdio: 'ignore' })
  const code = await bounded(new Promise((done, reject) => { second.once('error', reject); second.once('exit', done) }), 10000, 'single-instance activation')
  assert.equal(code, 0); return { action: 'second-instance', pid: second.pid, code }
}
async function domState() {
  return bounded(page.evaluate(() => {
    const first = document.querySelector('[role="menubar"][aria-label="IDE 菜单"] [role="menuitem"]'), active = document.activeElement
    return { documentFocused: document.hasFocus(), firstMenuFocused: !!first && active === first, activeTag: active?.tagName, activeRole: active?.getAttribute('role'), activeText: (active?.textContent || '').slice(0, 60) }
  }), 5000, 'DOM focus observation')
}
async function scenario(name, actions, hold = 0) {
  phase = name
  const item = { name, before: await probe('observe'), beforeDom: await domState(), actions: [] }; report.cases.push(item)
  for (const action of actions) { item.actions.push(action === 'second-instance' ? await activation() : await probe(action)); await pause(150) }
  item.after = await probe('observe')
  item.afterDom = await domState()
  item.statusOk = !!await rpc('status'); item.windowStateOk = !!await rpc('window-state')
  if (hold) { await pause(hold); item.held = await probe('observe'); item.heldStatusOk = !!await rpc('status') }
  if (item.after.flags & 0xC || item.held?.flags & 0xC) {
    await probe('deactivate'); item.afterDefocus = await probe('observe')
    item.defocusStatusOk = !!await rpc('status')
  }
  await probe('cancel'); await pause(200)
  item.cancelled = await probe('sample')
  item.cancelledStateOk = !!await rpc('window-state')
  item.menuEntered = !!((item.after.flags | (item.held?.flags || 0)) & 0xC)
  item.cleanCancellation = !(item.cancelled.flags & 0xC) && !item.cancelled.hung && item.cancelled.nullResponsive && item.cancelledStateOk
  await save(); console.log(JSON.stringify({ case: name, menuEntered: item.menuEntered, flags: item.after.flags, cpuSeconds: item.after.cpuSeconds, cleanCancellation: item.cleanCancellation, statusOk: item.statusOk }))
  assert.ok(item.statusOk && item.windowStateOk && item.cleanCancellation, `Unresponsive scenario: ${name}`)
  if (expectWebMenubar && ['SC_KEYMENU-lParam-zero', 'Alt-single-key', 'F10-single-key'].includes(name)) {
    assert.equal(item.after.flags & 0xC, 0, `${name} must not enter native system menu mode`)
    if (item.after.foregroundPid === app.pid && item.afterDom.documentFocused) {
      assert.equal(item.afterDom.firstMenuFocused, true, `${name} focuses the first IDE menu in the foreground`)
      item.foregroundMenuFocusVerified = true
    } else {
      item.foregroundMenuFocusVerified = false
      item.focusVerificationNote = 'Fixture was not the foreground WebView; this sample cannot establish foreground menu focus.'
    }
  }
  if (expectWebMenubar && name === 'Alt-Space') assert.equal(item.menuEntered, true, `${name} retains the native system menu`)
  if (expectWebMenubar && name === 'SC_MOUSEMENU') {
    const baselineCase = mouseBaseline?.cases?.find(value => value.name === name)
    assert.ok(mouseBaseline?.passed && baselineCase, 'SC_MOUSEMENU requires an observed baseline, not an assumed menu result')
    assert.equal(item.menuEntered, baselineCase.menuEntered, 'SC_MOUSEMENU preserves the baseline behavior for this synthetic message')
    item.baselineMenuEntered = baselineCase.menuEntered
  }
  await save()
}
try {
  app = spawn(join(root, 'Code-agent.exe'), ['--diagnostics-file', diagnostics, '--diagnostics-port', String(ports.diagnostics)], { cwd: out, env, windowsHide: !visibleFixture, stdio: 'ignore' })
  report.nativePid = app.pid; exited = new Promise((done, reject) => { app.once('error', reject); app.once('exit', (code, signal) => done({ code, signal })) }); exited.catch(() => {})
  await save()
  const ready = await wait(async () => { if (app.exitCode !== null) throw Error('Exited before ready'); const state = await readState(); if (state?.state === 'failed') throw Error(state.error); return state?.state === 'ready' ? state : null }, 'startup', 90000)
  hwnd = ready.windowHandle; report.windowHandle = hwnd; report.controllerPid = ready.controllerPid
  const pw = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
  browser = await (pw.default || pw).chromium.connectOverCDP(`http://127.0.0.1:${ports.diagnostics}`)
  page = await wait(() => browser.contexts().flatMap(context => context.pages()).find(candidate => candidate.url().startsWith(`http://127.0.0.1:${ports.frontend}/`)), 'workbench')
  const status = await rpc('status'); assert.ok(status); report.services = status.services.map(({ id, pid }) => ({ id, pid }))
  phase = 'quiet-130-seconds'
  const quietStart = performance.now(), quietEnd = quietStart + (mouseProbeOnly ? 0 : 130000)
  while (performance.now() < quietEnd) {
    const tick = performance.now(), sample = await probe('observe'); report.idle.push(sample)
    assert.ok(await rpc('status')); assert.ok(await rpc('window-state')); await save()
    await pause(Math.max(0, Math.min(15000 - (performance.now() - tick), quietEnd - performance.now())))
  }
  report.quietMilliseconds = Math.round(performance.now() - quietStart)
  report.idle.push(await probe('observe')); report.quietMenuEntered = report.idle.some(value => value.flags & 0xC)
  report.quietInputTicks = [...new Set(report.idle.map(value => value.lastInputTick).filter(value => value != null))]
  report.quietForegroundPids = [...new Set(report.idle.map(value => value.foregroundPid))]
  report.quietSessionInputUnchanged = report.quietInputTicks.length === 1 && report.idle.every(value => value.lastInputTick != null)
  console.log(JSON.stringify({ quietMilliseconds: report.quietMilliseconds, menuEntered: report.quietMenuEntered, samples: report.idle.length }))
  await save()
  if (!mouseProbeOnly) {
  await scenario('focus-switches', ['activate', 'deactivate', 'activate', 'deactivate', 'activate', 'deactivate', 'activate'])
  await scenario('single-instance-activation', ['second-instance', 'second-instance', 'second-instance'])
  await scenario('SC_KEYMENU-lParam-zero', ['menu-zero'], 15000)
  await scenario('Alt-single-key', ['activate', 'alt'])
  await scenario('F10-single-key', ['activate', 'f10'])
  await scenario('Alt-Space', ['activate', 'alt-space'])
  await scenario('caption-right-click', ['activate', 'caption-right-click'])
  }
  await scenario('SC_MOUSEMENU', ['activate', 'mouse-menu'])
  report.passed = !report.quietMenuEntered
} catch (error) { report.failure = error.stack || String(error) }
finally {
  phase = 'cleanup'
  if (app && app.exitCode === null && hwnd) {
    await probe('cancel').catch(() => {}); await rpc('exit').catch(() => {}); await probe('close').catch(() => {})
    try { report.close = await bounded(exited, 20000, 'normal close') } catch (error) { report.closeError = error.message }
  }
  if (browser) await browser.close().catch(() => {})
  report.remaining = { native: !gone(app?.pid), controller: !gone(report.controllerPid), services: (report.services || []).filter(service => !gone(service.pid)) }
  if (app?.exitCode !== 0 || report.remaining.native || report.remaining.controller || report.remaining.services.length) report.passed = false
  try { const log = await readFile(join(out, 'user-data/logs/native-lifecycle.log'), 'utf8'); report.heartbeatEvents = log.split(/\r?\n/).filter(line => line.includes('ui-heartbeat-')) } catch {}
  report.elapsedMilliseconds = Math.round(performance.now() - began); await save()
  console.log(JSON.stringify({ passed: report.passed, quietMenuEntered: report.quietMenuEntered, out, failure: report.failure, remaining: report.remaining }))
  if (!report.passed) process.exitCode = 1
}
