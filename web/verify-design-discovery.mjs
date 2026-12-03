// Real Vue renderer, with project discovery responses confined to fictitious projects.
// No production project, model runtime, process launch or remote request is used.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'
import { createServer } from 'node:http'
import vue from '@vitejs/plugin-vue'

const webRoot = path.dirname(fileURLToPath(import.meta.url))
const output = path.resolve(process.argv[2] || path.join(webRoot, '../.tmp/design-discovery-20261113'))
const longEntry = 'travel-reimbursement/frontend/very-long-project-directory-name/多层业务页面入口/index.html'
const secondEntry = 'packages/customer-portal/index.html'
const readyEntry = 'packages/already-running/index.html'
const otherEntry = 'other-project/frontend/index.html'
const odooDoc = 'custom_addons/account_asset_management/static/description/index.html'
const projects = {
  'discovery-fixture': [longEntry, secondEntry, readyEntry],
  'other-fixture': [otherEntry],
}
const environment = {
  [longEntry]: { frontend: 5173, api: 8080, ready: false },
  [secondEntry]: { frontend: 5273, api: 8180, ready: false },
  [readyEntry]: { frontend: 5373, api: 8280, ready: true },
  [otherEntry]: { frontend: 5473, api: 8380, ready: false },
}
const checks = [], calls = [], errors = [], unexpected = [], geometry = []
const sourceHashes = {}
let vite, browser, page, failure
await fs.mkdir(output, { recursive: true })

try {
  for (const relative of ['src/components/code/FrontendDesign.vue', 'src/lib/designAddresses.js', 'src/style.css']) sourceHashes[relative] = createHash('sha256').update(await fs.readFile(path.join(webRoot, relative))).digest('hex')
  const capabilityOrigin='http://127.0.0.1:59999'
  const fixtureEntry = `
import {createApp,h,ref} from 'vue';import FrontendDesign from '/src/components/code/FrontendDesign.vue';import {api} from '/src/api.js';import '/src/style.css';
const projects=${JSON.stringify(projects)},environment=${JSON.stringify(environment)},odooDoc=${JSON.stringify(odooDoc)};
window.fixtureCalls=[];window.fixtureHold=null;window.fixtureRelease=null;window.fixtureWaiting=false;
api.code.designSourceLayouts=async()=>({views:[],default_id:''});
api.code.designInfo=async project=>{
  window.fixtureCalls.push({project,kind:'info'});
  if(project==='odoo-fixture')return {project_kind:'odoo',default_entry_path:'',entries:[{path:odooDoc,label:odooDoc,kind:'documentation'}]};
  return {entries:projects[project].map(path=>({path,label:path,runtime:null,api_suggested_url:''}))}
};
api.code.designPreview=async(project,body)=>{
  window.fixtureCalls.push({project,kind:'preview',...body});
  if(project==='odoo-fixture')return {entry_path:odooDoc,entry_sha1:'doc-sha',stylesheet:{path:'',text:'',sha1:''},runtime:{requires_dev_server:false},source_kind:'static',html:'<!doctype html><html><body><h1>Assets Management</h1></body></html>'};
  if(window.fixtureHold?.project===project&&window.fixtureHold?.entry===body.entry_path){window.fixtureHold=null;window.fixtureWaiting=true;await new Promise(resolve=>window.fixtureRelease=resolve);window.fixtureWaiting=false}
  const entry=body.entry_path,env=environment[entry],directory=entry.slice(0,entry.lastIndexOf('/'));
  const runtime={requires_dev_server:true,reason:'入口引用未编译源码，需要项目开发服务编译后预览。',source_entry:directory+'/src/main.js',working_dir:directory,command:'npm run dev',suggested_url:'http://127.0.0.1:'+env.frontend+'/'};
  const apiUrl='http://127.0.0.1:'+env.api+'/api/';
  const metadata={entry_path:entry,entry_sha1:'fixture-entry-sha',stylesheet:{path:directory+'/code-agent.design.css',text:'',sha1:'fixture-style-sha'},runtime,api_suggested_url:apiUrl,discovery:{frontend:{url:runtime.suggested_url,source:env.ready?'正在运行的项目联调服务':directory+'/vite.config.js',ready:env.ready},api:{url:apiUrl,source:directory+'/vite.config.js · /api 代理',ready:false}}};
  return body.url?{...metadata,html:'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>虚构前端服务</title></head><body><main style="padding:30px;font-family:system-ui"><h1>虚构前端服务已载入</h1><p>本页面仅用于验证地址切换与画布连接。</p></main></body></html>',source_kind:'dev-server',base_url:'${capabilityOrigin}/api/v1/code/frontend-design-assets/fixture/',api_url:body.api_url||'',api_proxy_url:body.api_url?'${capabilityOrigin}/api/v1/code/frontend-design-api/fixture/':''}:metadata
};
const originalFetch=window.fetch.bind(window);window.fetch=(resource,options={})=>{
 const url=new URL(typeof resource==='string'?resource:resource.url,location.href),match=url.pathname.match(/^\\/api\\/v1\\/code\\/projects\\/(discovery-fixture|other-fixture|odoo-fixture)\\/frontend-design(?:\\/(preview))?$/);
 if(match){const operation=match[2]?api.code.designPreview(match[1],JSON.parse(options.body)):api.code.designInfo(match[1]);return Promise.resolve(operation).then(body=>new Response(JSON.stringify(body),{headers:{'Content-Type':'application/json'}}))}
 return originalFetch(resource,options)
};
const project=ref('discovery-fixture');window.changeProject=id=>project.value=id;window.fixtureErrors=[];
createApp({render:()=>h(FrontendDesign,{projectId:project.value,onError:error=>window.fixtureErrors.push(error)})}).mount('#fixture');
`
  console.log('Bundling real Vue component for isolated browser fixture')
  const bundle=await build({configFile:false,root:webRoot,define:{'process.env.NODE_ENV':JSON.stringify('production')},plugins:[{name:'design-discovery-fixture',resolveId(id){if(id.endsWith('virtual:design-discovery'))return 'virtual:design-discovery'},load(id){if(id==='virtual:design-discovery')return fixtureEntry}},vue()],logLevel:'warn',build:{write:false,minify:false,lib:{entry:'virtual:design-discovery',name:'DesignDiscoveryFixture',formats:['iife']},rollupOptions:{output:{inlineDynamicImports:true}}}})
  const chunks=bundle.output||bundle[0].output
  const code=chunks.find(item=>item.type==='chunk').code
  const css=chunks.filter(item=>item.type==='asset'&&item.fileName.endsWith('.css')).map(item=>item.source).join('\n')
  const fixture='<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Frontend discovery fixture</title><style>'+css+'</style><style>html,body,#fixture{margin:0;width:100%;height:100%;overflow:hidden}#fixture{padding:12px;box-sizing:border-box;background:white}</style><div id="fixture"></div><script>'+code.replace(/<\/script/gi,'<\\/script')+'</script></html>'
  await fs.writeFile(path.join(output,'fixture.html'),fixture)
  vite=createServer((request,response)=>{response.setHeader('Content-Type','text/html; charset=utf-8');response.end(fixture)})
  await new Promise(resolve=>vite.listen(0,'127.0.0.1',resolve))
  const base='http://127.0.0.1:'+vite.address().port
  const module = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
  browser = await (module.default || module).chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true })
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 }, serviceWorkers: 'block' })
  page = await context.newPage(); page.setDefaultTimeout(15000)
  const allCalls = () => page.evaluate(() => window.fixtureCalls)
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', request=>{if(!request.url().startsWith(base+'/'))unexpected.push(request.method()+' '+request.url())})
  page.on('dialog', async dialog => { unexpected.push('Unexpected native dialog'); await dialog.dismiss() })
  const entrySelect = () => page.getByLabel('项目页面入口', { exact: true })
  const frontend = () => page.getByLabel('前端开发服务地址', { exact: true })
  const api = () => page.getByLabel('项目接口服务地址', { exact: true })
  const idle = () => page.waitForFunction(() => {
    const input = document.querySelector('[aria-label="前端开发服务地址"]')
    return input && !input.disabled
  }, null, { polling: 50 })
  const select = async entry => { await entrySelect().selectOption(entry); await idle() }
  const expectAddresses = async (front, backend) => {
    await page.waitForFunction(([front, backend]) => document.querySelector('[aria-label="前端开发服务地址"]')?.value === front && document.querySelector('[aria-label="项目接口服务地址"]')?.value === backend, [front, backend], { polling: 50 })
    assert.equal(await frontend().inputValue(), front); assert.equal(await api().inputValue(), backend)
  }
  const snapshot = async width => {
    await page.setViewportSize({ width, height: 960 })
    const result = await page.evaluate(() => {
      const selectors = ['.source-bar', '.entry-label', '[aria-label="项目页面入口"]', '.url-label', '.api-bar', '.address-discovery']
      const boxes = Object.fromEntries(selectors.map(selector => {
        const element = document.querySelector(selector); if (!element) return [selector, null]
        const rect = element.getBoundingClientRect(), style = getComputedStyle(element)
        return [selector, { x: rect.x, y: rect.y, width: rect.width, height: rect.height, right: rect.right, bottom: rect.bottom, whiteSpace: style.whiteSpace, overflow: style.overflow, scrollWidth: element.scrollWidth, clientWidth: element.clientWidth }]
      }))
      return { width: window.innerWidth, documentWidth: document.documentElement.scrollWidth, boxes }
    })
    geometry.push(result)
    assert.ok(result.documentWidth <= width + 1, `No document overflow at ${width}px`)
    for (const [selector, rect] of Object.entries(result.boxes)) {
      assert.ok(rect, `${selector} exists`)
      assert.ok(rect.x >= -1 && rect.right <= width + 1, `${selector} stays in ${width}px viewport`)
    }
    const entry = result.boxes['.entry-label'], url = result.boxes['.url-label']
    assert.ok(entry.right <= url.x + 1 || entry.bottom <= url.y + 1 || url.bottom <= entry.y + 1, 'Entry and frontend URL do not overlap')
    assert.ok(result.boxes['[aria-label="项目页面入口"]'].height <= 48, 'Long selected path remains a single-height control')
    await page.screenshot({ path: path.join(output, `discovery-${width}.png`) })
    if(width===1440){
      const arrow=await page.locator('.entry-chevron').evaluate(element=>{const rect=element.getBoundingClientRect(),style=getComputedStyle(element);return {width:rect.width,height:rect.height,right:rect.right,pointerEvents:style.pointerEvents,icon:!!element.querySelector('svg')}})
      assert.ok(arrow.width>=20&&arrow.height>=14&&arrow.icon,'The entry has a stable visible standalone chevron')
      assert.equal(arrow.pointerEvents,'none','The chevron does not block select interaction')
      await page.locator('.entry-label').screenshot({path:path.join(output,'entry-arrow-after.png')})
      await entrySelect().focus();await entrySelect().press('Space')
      assert.equal(await entrySelect().evaluate(element=>element.matches(':open')),true,'The enhanced select opens with the keyboard')
      await page.screenshot({path:path.join(output,'discovery-dropdown-1440.png')})
      await entrySelect().press('Escape');assert.equal(await entrySelect().inputValue(),longEntry)
    }
    if(width===390){
      const visibility=await page.locator('.service-state').evaluate(element=>({top:element.getBoundingClientRect().top,titleTop:element.querySelector('strong').getBoundingClientRect().top,scrollHeight:element.scrollHeight,clientHeight:element.clientHeight}))
      assert.ok(visibility.titleTop>=visibility.top,'The service heading remains reachable above long narrow content')
      assert.ok(visibility.scrollHeight>visibility.clientHeight,'Long service metadata uses local vertical scrolling')
      await page.locator('.service-state').evaluate(element=>element.scrollTop=element.scrollHeight)
      const bottomVisible=await page.locator('.service-state').evaluate(element=>element.querySelector('.service-footnote').getBoundingClientRect().bottom<=element.getBoundingClientRect().bottom+1)
      assert.ok(bottomVisible,'The suggested service address and connection note remain reachable by scrolling')
      await page.screenshot({path:path.join(output,'discovery-390-scroll.png')})
      await page.locator('.service-state').evaluate(element=>element.scrollTop=0)
    }
  }

  console.log('Checking automatic project metadata and toolbar geometry')
  await page.goto(base + '/__design-discovery', { waitUntil: 'commit' }); await idle()
  await expectAddresses('http://127.0.0.1:5173/', 'http://127.0.0.1:8080/api/')
  assert.equal((await allCalls()).filter(call => call.kind === 'preview' && call.url).length, 0, 'Configuration-only discovery never implies running or connects automatically')
  assert.match(await page.locator('.address-discovery').textContent(), /vite\.config\.js/)
  assert.match(await page.locator('.address-discovery').textContent(), /待连接/)
  assert.match(await entrySelect().getAttribute('title') || await page.locator('.entry-label').getAttribute('title') || '', /index\.html/)
  for (const width of [1440, 768, 390]) await snapshot(width)
  checks.push('Detected config addresses populate both fields, retain source and unconnected state; long paths fit 1440/768/390px')

  await page.setViewportSize({ width: 1440, height: 960 })
  await frontend().fill('http://localhost:5911/'); await api().fill('http://localhost:8911/api/')
  await select(secondEntry); await expectAddresses('http://127.0.0.1:5273/', 'http://127.0.0.1:8180/api/')
  await select(longEntry); await expectAddresses('http://localhost:5911/', 'http://localhost:8911/api/')
  await frontend().fill(''); await api().fill('')
  await select(secondEntry); await select(longEntry); await expectAddresses('', '')
  await page.reload({ waitUntil: 'commit' }); await idle(); await expectAddresses('', '')
  checks.push('Switching entries isolates addresses; manual edits and explicit empty fields survive switch and reload')

  console.log('Checking running service auto-connect and disconnect persistence')
  const beforeReady = (await allCalls()).length
  await select(readyEntry); await expectAddresses('http://127.0.0.1:5373/', 'http://127.0.0.1:8280/api/')
  await page.waitForFunction(() => document.querySelector('.design-footer')?.textContent.includes('画布已连接'), null, { polling: 50 })
  assert.equal((await allCalls()).slice(beforeReady).filter(call => call.entry_path === readyEntry && call.url).length, 1, 'Running service auto-connects once')
  assert.match(await page.locator('.address-discovery').textContent(), /已连接/)
  await page.getByRole('button', { name: '断开接口', exact: true }).click(); await idle(); await expectAddresses('http://127.0.0.1:5373/', '')
  const beforeReturn = (await allCalls()).length
  await select(secondEntry); await select(readyEntry); await expectAddresses('http://127.0.0.1:5373/', '')
  assert.equal((await allCalls()).slice(beforeReturn).filter(call => call.entry_path === readyEntry && call.url).length, 0, 'Revisiting an automatically connected entry does not create an auto-connect loop')
  checks.push('Existing running service auto-connects once; explicit API disconnect survives entry switch')

  console.log('Checking late project response isolation')
  await page.evaluate(entry => window.fixtureHold={entry,project:'discovery-fixture'}, longEntry)
  await entrySelect().selectOption(longEntry); await page.waitForFunction(() => window.fixtureWaiting, null, { polling: 50 })
  await page.evaluate(() => window.changeProject('other-fixture')); await idle()
  await expectAddresses('http://127.0.0.1:5473/', 'http://127.0.0.1:8380/api/')
  await page.evaluate(() => window.fixtureRelease()); await page.waitForTimeout(100)
  await expectAddresses('http://127.0.0.1:5473/', 'http://127.0.0.1:8380/api/')
  assert.equal(await entrySelect().inputValue(), otherEntry)
  await page.evaluate(() => window.changeProject('discovery-fixture')); await idle(); await expectAddresses('', '')
  checks.push('Late previous-project metadata never overwrites the active project, and returning restores the correct entry')

  console.log('Checking projects with module documentation and a manually entered browser URL')
  await page.evaluate(doc => {
    localStorage.setItem('code-agent-frontend-design-v1:odoo-fixture', JSON.stringify({ version: 2, entryPath: doc }))
    window.changeProject('odoo-fixture')
  }, odooDoc)
  await entrySelect().locator('option').filter({hasText: odooDoc}).waitFor({state: 'attached'})
  assert.equal(await entrySelect().inputValue(), '')
  assert.equal(await page.getByTitle('前端设计预览').count(), 0)
  assert.equal((await allCalls()).filter(call => call.project === 'odoo-fixture' && call.kind === 'preview').length, 0)
  await entrySelect().selectOption('browser:')
  const odooAddress = page.getByLabel('本机服务地址')
  const opener = page.getByRole('link', { name: '在浏览器打开' })
  await odooAddress.fill('https://example.invalid/odoo')
  assert.equal(await opener.getAttribute('href'), null)
  assert.equal(await opener.getAttribute('aria-disabled'), 'true')
  const isolatedService = 'http://127.0.0.1:19180/odoo'
  await context.route(isolatedService, route => route.fulfill({ contentType: 'text/html', body: '<h1>Fixture Odoo service</h1>' }))
  await odooAddress.fill(isolatedService)
  assert.equal(await opener.getAttribute('href'), isolatedService)
  const [popup] = await Promise.all([page.waitForEvent('popup'), opener.click()])
  await popup.getByRole('heading', { name: 'Fixture Odoo service' }).waitFor()
  assert.equal(await popup.evaluate(() => window.opener), null)
  await popup.close()
  await page.evaluate(() => {
    window.__CODE_AGENT_DESKTOP__ = { integrated: true }
    const listeners = new Set()
    window.fixtureDesktopRequests = []
    window.chrome.webview = {
      addEventListener: (_, callback) => listeners.add(callback),
      postMessage: request => {
        window.fixtureDesktopRequests.push(request)
        queueMicrotask(() => {
          for (const listener of listeners) listener({ data: { channel: request.channel, id: request.id, ok: true, result: { opened: true } } })
        })
      },
    }
  })
  await opener.click()
  assert.deepEqual(await page.evaluate(() => window.fixtureDesktopRequests.map(({ method, params }) => ({ method, params }))), [
    { method: 'open-local-browser', params: { url: isolatedService } },
  ])
  assert.equal(context.pages().length, 1)
  await page.screenshot({ path: path.join(output, 'odoo-service-desktop.png') })
  await page.setViewportSize({ width: 390, height: 844 })
  assert.ok(await odooAddress.isVisible())
  assert.ok(await opener.isVisible())
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390)
  await page.screenshot({ path: path.join(output, 'odoo-service-390.png') })
  await page.setViewportSize({ width: 1440, height: 960 })
  await entrySelect().selectOption(odooDoc)
  await page.frameLocator('iframe[title="前端设计预览"]').getByRole('heading', { name: 'Assets Management' }).waitFor()
  await page.reload({ waitUntil: 'commit' })
  await page.waitForFunction(() => typeof window.changeProject === 'function')
  await page.evaluate(() => window.changeProject('odoo-fixture'))
  await opener.waitFor()
  assert.equal(await opener.getAttribute('href'), isolatedService)
  assert.equal(await page.getByTitle('前端设计预览').count(), 0)
  assert.equal((await allCalls()).filter(call => call.project === 'odoo-fixture' && call.kind === 'preview').length, 0)
  checks.push('module descriptions can be opened explicitly and a subsequent visit returns to the saved business URL without previewing documentation')

  assert.deepEqual(errors, []); assert.deepEqual(unexpected, [])
  assert.deepEqual(await page.evaluate(() => window.fixtureErrors), [])
  calls.push(...await allCalls())
} catch (error) {
  failure = error
  console.error(error.stack || error.message)
  if(page) { try { calls.push(...await page.evaluate(() => window.fixtureCalls || [])) } catch {} }
  if (page) { try { await page.screenshot({ path: path.join(output, 'failure.png') }); await fs.writeFile(path.join(output, 'failure.html'), await page.content()) } catch {} }
} finally {
  const report = { ok: !failure, checkedAt: new Date().toISOString(), validationMode: 'Production Vue component and global CSS, isolated IIFE build, browser-stubbed project APIs; no production service or model request', sourceHashes, checks, calls, geometry, errors, unexpected, failure: failure?.stack || null }
  await fs.writeFile(path.join(output, 'report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify({ ok: report.ok, checks: checks.length, output, failure: failure?.message || null }))
  if (browser) await browser.close()
  if(vite){vite.closeAllConnections();await new Promise(resolve=>vite.close(resolve))}
}
if (failure) process.exitCode = 1
