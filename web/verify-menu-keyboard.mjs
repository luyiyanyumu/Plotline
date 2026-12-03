// Real Vue menu/desktop-bridge keyboard integration in an isolated browser.
// No project, service configuration, API or model calls are used.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'

const root = path.dirname(fileURLToPath(import.meta.url))
const output = path.resolve(root, '../.tmp/menu-keyboard-20261111')
await fs.mkdir(output, { recursive: true })
const report = { passed: false, scenarios: [], errors: [], unexpected: [] }
let vite, browser
try {
  vite = await createServer({ configFile: false, root, plugins: [vue()],
    cacheDir: path.join(root, 'node_modules/.vite-menu-keyboard-fixture'),
    server: { host: '127.0.0.1', port: 0, strictPort: false, watch: null },
    optimizeDeps: { noDiscovery: true, entries: [], include: ['vue'] }, logLevel: 'warn' })
  await vite.listen()
  const base = `http://127.0.0.1:${vite.httpServer.address().port}`
  const compiled = await (await fetch(`${base}/src/components/code/IdeMenuBar.vue`)).text()
  const vuePath = compiled.match(/from ["']([^"']*vue\.js[^"']*)["']/)?.[1]
  assert.ok(vuePath, 'The production Vue component must compile')
  const pw = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
  browser = await (pw.default || pw).chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true })
  const page = await browser.newPage({ viewport: { width: 960, height: 700 }, serviceWorkers: 'block' })
  page.setDefaultTimeout(10000)
  page.on('pageerror', error => report.errors.push(error.message))
  const fixture = `<!doctype html><html><body><input id="editor" aria-label="Editor"><div id="app"></div><input id="after" aria-label="After menu">
    <script>window.sent=[];window.nativeListeners=new Set();window.__CODE_AGENT_DESKTOP__={integrated:true,integratedTitlebar:true};
    window.chrome=window.chrome||{};window.chrome.webview={postMessage:v=>window.sent.push(v),addEventListener:(_,f)=>window.nativeListeners.add(f),removeEventListener:(_,f)=>window.nativeListeners.delete(f)};
    window.nativeFocus=()=>Promise.all([...window.nativeListeners].map(f=>f({data:{channel:'code-agent-desktop',event:'focus-menubar'}})));
    </script><script type="module">import{createApp,h,ref,nextTick}from'${vuePath}';import Menu from'/src/components/code/IdeMenuBar.vue';
    const shown=ref(true),disabledFirst=ref(false);window.commands=[];
    window.showMenu=async value=>{shown.value=value;await nextTick()};window.disableFirst=async value=>{disabledFirst.value=value;await nextTick()};
    createApp({render:()=>shown.value?h(Menu,{menus:[{id:'file',label:'File',disabled:disabledFirst.value,items:[{id:'new',label:'New'},{id:'disabled',label:'Disabled',disabled:true},{id:'open',label:'Open'}]},{id:'edit',label:'Edit',items:[{id:'copy',label:'Copy'}]}],onCommand:value=>window.commands.push(value)}):null}).mount('#app');window.fixtureReady=true;
    </script></body></html>`
  await page.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.origin !== base || url.pathname.startsWith('/api/')) { report.unexpected.push(url.href); return route.abort() }
    if (url.pathname === '/__menu-keyboard-fixture') return route.fulfill({ contentType: 'text/html', body: fixture })
    return route.continue()
  })
  await page.goto(`${base}/__menu-keyboard-fixture`)
  await page.waitForFunction(() => window.fixtureReady && window.nativeListeners.size === 1)
  const active = () => page.evaluate(() => document.activeElement?.id || document.activeElement?.textContent)
  const focus = async () => { await page.evaluate(() => window.nativeFocus()) }
  const passed = scenario => report.scenarios.push({ scenario, passed: true })

  await page.locator('#editor').focus()
  await focus()
  assert.equal(await active(), 'File')
  assert.equal(await page.locator('[role="menu"]').count(), 0, 'Native menu entry only focuses the web menubar')
  await page.keyboard.press('ArrowRight'); assert.equal(await active(), 'Edit')
  await page.keyboard.press('Enter'); await page.getByRole('menuitem', { name: 'Copy', exact: true }).waitFor()
  assert.equal(await active(), 'Copy')
  await page.keyboard.press('Escape'); assert.equal(await active(), 'Edit')
  await page.keyboard.press('Escape'); assert.equal(await active(), 'editor')
  passed('native-entry-arrow-enter-escape-restores-editor')

  await focus(); await focus()
  await page.keyboard.press('Escape'); assert.equal(await active(), 'editor')
  await focus(); await page.keyboard.press('Tab'); assert.equal(await active(), 'after')
  passed('repeated-entry-retains-original-focus-and-tab-exits')

  await page.locator('#editor').focus(); await focus(); await page.keyboard.press('ArrowDown')
  await page.getByRole('menuitem', { name: 'New', exact: true }).waitFor()
  await page.keyboard.press('ArrowDown'); assert.equal(await active(), 'Open')
  await page.keyboard.press('Enter')
  assert.deepEqual(await page.evaluate(() => window.commands), ['open'])
  passed('existing-menu-command-and-disabled-item-navigation')

  await page.locator('#editor').focus()
  await page.evaluate(() => Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' }))
  await focus(); assert.equal(await active(), 'editor')
  await page.evaluate(() => { delete document.visibilityState; document.hasFocus = () => false })
  await focus(); assert.equal(await active(), 'editor')
  await page.evaluate(() => { delete document.hasFocus })
  passed('hidden-or-unfocused-workbench-does-not-steal-focus')

  await page.evaluate(() => {
    const dialog = document.createElement('section')
    dialog.id = 'modal'; dialog.setAttribute('role', 'dialog'); dialog.setAttribute('aria-modal', 'true')
    dialog.innerHTML = '<input id="modal-input">'; document.body.append(dialog)
    document.querySelector('#modal-input').focus()
  })
  await focus(); assert.equal(await active(), 'modal-input')
  await page.evaluate(() => { document.querySelector('#modal').style.display = 'none'; document.querySelector('#editor').focus() })
  await focus(); assert.equal(await active(), 'File', 'Hidden modal placeholders do not block the menu')
  await page.keyboard.press('Escape'); assert.equal(await active(), 'editor')
  await page.evaluate(() => document.querySelector('#modal').remove())
  await page.evaluate(() => {
    const dialog = document.createElement('dialog'); dialog.id = 'native-dialog'
    dialog.innerHTML = '<input id="dialog-input">'; document.body.append(dialog); dialog.showModal()
    document.querySelector('#dialog-input').focus()
  })
  await focus(); assert.equal(await active(), 'dialog-input')
  await page.evaluate(() => { document.querySelector('#native-dialog').close(); document.querySelector('#native-dialog').remove() })
  await page.locator('#editor').focus()
  passed('visible-aria-and-native-modal-retain-focus')

  await page.evaluate(() => window.disableFirst(true)); await focus()
  assert.equal(await active(), 'Edit')
  await page.keyboard.press('Escape'); assert.equal(await active(), 'editor')
  await page.evaluate(() => window.disableFirst(false))
  passed('native-entry-selects-first-available-menu')

  await focus(); await page.locator('#after').focus()
  await page.getByRole('menuitem', { name: 'File', exact: true }).focus()
  await page.keyboard.press('Escape'); assert.equal(await active(), 'File', 'External focus cancels the previous return target')
  await page.locator('#editor').focus(); await focus()
  await page.evaluate(() => window.dispatchEvent(new Event('blur')))
  await page.keyboard.press('Escape'); assert.equal(await active(), 'File', 'Blur cancels the previous return target')
  passed('outside-focus-and-window-blur-clear-return-target')

  await page.evaluate(() => window.showMenu(false)); await page.locator('#editor').focus(); await focus()
  assert.equal(await active(), 'editor')
  await page.evaluate(() => window.showMenu(true)); await focus(); assert.equal(await active(), 'File')
  await page.keyboard.press('Escape'); assert.equal(await active(), 'editor')
  assert.deepEqual(await page.evaluate(() => window.sent), [], 'No native action/RPC is sent by the menu')
  passed('unmount-remount-cleans-subscription-without-rpc')

  const shortcuts = await page.locator('#editor').evaluate(input => [' ', 'ArrowLeft', 'ArrowRight', 'F4'].map(key => {
    const event = new KeyboardEvent('keydown', { key, altKey: true, bubbles: true, cancelable: true })
    input.dispatchEvent(event); return { key, prevented: event.defaultPrevented }
  }))
  assert.ok(shortcuts.every(item => !item.prevented))
  passed('system-and-navigation-alt-shortcuts-remain-untouched')
  assert.deepEqual(report.errors, []); assert.deepEqual(report.unexpected, [])
  report.passed = true
} catch (error) { report.failure = error.stack || String(error); process.exitCode = 1 }
finally {
  await browser?.close(); await vite?.close()
  await fs.writeFile(path.join(output, 'report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify(report, null, 2))
}
