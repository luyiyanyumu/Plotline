import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const run = promisify(execFile)
const compiler = join(process.env.WINDIR || 'C:/Windows', 'Microsoft.NET/Framework64/v4.0.30319/csc.exe')

test('native response-body I/O keeps the real WinForms message pump responsive under faults', {
  skip: process.platform !== 'win32' || !existsSync(compiler), timeout: 25000,
}, async t => {
  const scratch = join(root, '.tmp')
  await mkdir(scratch, { recursive: true })
  const directory = await mkdtemp(join(scratch, 'native-response-body-'))
  const executable = join(directory, 'NativeResponseBodyVerification.exe')
  await run(compiler, ['/nologo', '/target:winexe', '/platform:x64', '/utf8output',
    '/main:CodeAgent.DesktopLauncher.NativeResponseBodyVerification', `/out:${executable}`,
    '/reference:System.dll', '/reference:System.Core.dll', '/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll',
    join(root, 'desktop/launcher/NativeResponseBody.cs'),
    join(root, 'npm/tests/fixtures/NativeResponseBodyVerification.cs'),
  ], { cwd: root, windowsHide: true, timeout: 15000, maxBuffer: 1024 * 1024 })
  let executionFailure
  try {
    await run(executable, [directory], { cwd: directory, windowsHide: true, timeout: 15000, maxBuffer: 1024 * 1024 })
  } catch (error) { executionFailure = error }
  const report = JSON.parse((await readFile(join(directory, 'report.json'), 'utf8')).replace(/^\uFEFF/, ''))
  t.diagnostic(`Native fault-injection evidence: ${join(directory, 'report.json')}`)
  assert.equal(report.passed, true, JSON.stringify(report.scenarios))
  assert.equal(executionFailure, undefined)
  assert.equal(report.scenarios.length, 8)
  assert.ok(report.scenarios.every(row => row.passed))
})

test('WebView download confirmation defers the callback and always completes its deferral', async () => {
  const source = await readFile(join(root, 'desktop/launcher/Program.cs'), 'utf8')
  const start = source.indexOf('core.DownloadStarting +=')
  const end = source.indexOf('private void ReplyDesktop', start)
  assert.ok(start >= 0 && end > start, 'DownloadStarting callback must be present')
  const download = source.slice(start, end)
  const deferral = download.indexOf('GetDeferral(')
  const deferredUi = download.indexOf('BeginInvoke(')
  const dialog = download.indexOf('ShowDialog(')
  assert.ok(deferral >= 0 && deferredUi > deferral && dialog > deferredUi,
    'Obtain a WebView2 deferral before posting the modal picker to the UI queue')
  const completeHelper = /Action\s+(\w+)\s*=\s*delegate[\s\S]*?deferral\.Complete\(\)/.exec(download)?.[1]
  assert.ok(/finally\s*\{[^}]*\.Complete\(\)/s.test(download)
    || completeHelper && new RegExp(`finally\\s*\\{[^}]*${completeHelper}\\(\\)`).test(download),
  'Closing, cancellation and dialog failures must release the deferred WebView2 callback')
  assert.match(download, /args\.Cancel\s*=\s*true/)
  assert.match(download, /IsDisposed|Disposing|closing/)
  assert.match(download, /HandleDestroyed/)
})
