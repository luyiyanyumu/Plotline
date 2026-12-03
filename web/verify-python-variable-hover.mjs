import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'

const origin = new URL(process.argv[2] || 'http://127.0.0.1:5189').origin
const output = path.resolve(process.argv[3] || '../.tmp/python-variable-hover-browser')
const real = path.resolve(process.argv[4] || '../.tmp/python-variable-hover-real-exact')
const remainingOnly = process.argv.includes('--remaining')
fs.mkdirSync(output, { recursive: true })
const capture = JSON.parse(fs.readFileSync(path.join(real, 'report.json'), 'utf8'))
assert.equal(capture.passed, true)
assert.equal(capture.server, 'pyright')
const fixtureSource = fs.readFileSync(path.join(real, 'project/ops-panel.py'), 'utf8')
const receipt = capture.receipts.declaration.result
const source = '\n'.repeat(48) + fixtureSource
const module = await (await fetch(`${origin}/src/components/code/EditorPane.vue`)).text()
const vue = module.match(/from\s+["']([^"']*\/vue\.js\?[^"']+)["']/)?.[1]
assert.ok(vue)
const monacoPath = module.match(/import\(["']([^"']*\/monacoSetup\.js[^"']*)["']\)/)?.[1]
const lspPath = module.match(/import\(["']([^"']*\/lspClient\.js[^"']*)["']\)/)?.[1]
const hoverPath = module.match(/from\s+["']([^"']*\/tokenHover\.js[^"']*)["']/)?.[1]
assert.ok(monacoPath && lspPath && hoverPath, 'Use the component module identities, including Vite revision queries')
const data = JSON.stringify({ source, receipt }).replaceAll('<', '\\u003c')
const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="data:,"><title>Python变量说明验收</title><style>html,body,#app{height:100%;margin:0;overflow:hidden}.fixture{height:100%;display:flex;flex-direction:column}.head{height:42px;flex:none;border-bottom:1px solid var(--border);padding:0 14px;display:flex;gap:16px;align-items:center;font:13px system-ui;color:var(--muted)}.head strong{color:var(--text)}.main{display:flex;flex:1;min-height:0;padding:12px}.main>.pane{flex:1;min-width:0;border:1px solid var(--border);border-radius:8px;overflow:hidden}@media(max-width:600px){.main{padding:5px}.head{font-size:11px;padding:0 7px}}</style></head><body><div id="app"></div><script type="module">
import {createApp,h,ref} from '${vue}';
import EditorPane from '/src/components/code/EditorPane.vue';
import {ensureMonaco} from '${monacoPath}';
import {getTokenHover,resolveTokenHover} from '${hoverPath}';
import {LspClient} from '${lspPath}';
import '/src/style.css';
const {source,receipt}=${data};
const fixture=window.pythonHoverFixture={frames:[],messages:[],saves:[],changes:[],sockets:[],hoverResults:[],hoverErrors:[],getTokenHover,resolveTokenHover};
class Socket extends EventTarget{static CONNECTING=0;static OPEN=1;static CLOSING=2;static CLOSED=3;constructor(url){super();this.url=String(url);this.readyState=0;this.docs=new Map();fixture.sockets.push(this);queueMicrotask(()=>{this.readyState=1;this.emit('open',new Event('open'));this.message({method:'code-agent/ready',params:{server:'pyright',capabilities:{hoverProvider:true,textDocumentSync:{change:1}}}})})}emit(type,event){this.dispatchEvent(event);this['on'+type]?.(event)}message(value){fixture.messages.push(value);if(this.readyState===1)this.emit('message',new MessageEvent('message',{data:JSON.stringify(value)}))}send(raw){const frame=JSON.parse(raw);fixture.frames.push(frame);const uri=frame.params?.textDocument?.uri;if(frame.method==='textDocument/didOpen')this.docs.set(uri,{...frame.params.textDocument});if(frame.method==='textDocument/didChange'){const d=this.docs.get(uri);if(d)d.text=frame.params.contentChanges[0].text}if(frame.method==='textDocument/didClose')this.docs.delete(uri);if(frame.id===undefined)return;let result=null;if(frame.method==='textDocument/hover'){const position=frame.params.position,line=this.docs.get(uri)?.text.split('\\n')[position.line]||'',at=line.indexOf('SCHEDULES');if(at>=0&&at<=position.character&&position.character<=at+9)result={...receipt,range:{start:{line:position.line,character:at},end:{line:position.line,character:at+9}}}}queueMicrotask(()=>this.message({id:frame.id,result}))}close(){this.readyState=3;this.emit('close',new CloseEvent('close',{code:1000}))}}
window.WebSocket=Socket;
const originalHover=LspClient.prototype.hover;LspClient.prototype.hover=async function(...args){try{const result=await originalHover.apply(this,args);fixture.hoverResults.push(result);return result}catch(error){fixture.hoverErrors.push({name:error.name,message:error.message});throw error}};
const pane=ref(null),file={path:'ops/ops-panel.py',lang:'python',text:source,diskText:'SCHEDULES = {}\\n',dirty:true,uri:'file:///E:/isolated-python-hover/ops/ops-panel.py',sha1:'disk-baseline',editable:true,total_lines:source.split('\\n').length,size:source.length};
createApp({render:()=>h('div',{class:'fixture'},[h('header',{class:'head'},[h('strong','Python 变量悬停说明'),h('span','真实 Pyright 原始回执 · 未保存草稿 · 独立示例')]),h('main',{class:'main'},[h(EditorPane,{ref:pane,file,documentKey:'python-hover/main/'+file.path,documents:[{key:'python-hover/main/'+file.path,file}],projectId:'python-hover',tree:'main',readonly:false,compactToolbar:true,lspServer:{id:'pyright',available:true,languages:['python']},languageServers:[{id:'pyright',available:true,languages:['python']}],onChange:value=>fixture.changes.push(value),onSave:value=>fixture.saves.push(value)})])])}).mount('#app');
Object.assign(fixture,{pane,source,receipt,editor:()=>ensureMonaco().editor.getEditors().find(e=>e.getDomNode()?.isConnected),position(occurrence=0){const m=this.editor().getModel();let at=-1;for(let i=0;i<=occurrence;i++)at=m.getValue().indexOf('SCHEDULES',at+1);return m.getPositionAt(at+3)}});
</script></body></html>`
fs.writeFileSync(path.join(output, 'fixture.html'), html)
const pw = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
const browser = await (pw.default || pw).chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true,
  args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests'] })
const report = { passed: false, checks: [], screenshots: [], observations: {}, errors: [], unexpected: [], apiRequests: [], modelRequests: 0, businessWrites: 0, realReceipt: path.join(real, 'report.json') }
let page, stage = 'mount'
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })
  await context.route('**/*', route => {
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== origin) { report.unexpected.push(url.href); return route.abort() }
    if (url.pathname === '/__python-hover-fixture') return route.fulfill({ contentType: 'text/html', body: html })
    if (url.pathname.startsWith('/api/') || url.pathname === '/healthz') {
      report.apiRequests.push(`${request.method()} ${url.pathname}`)
      if (request.method() === 'GET' && /\/(lsp|language|diagnostics|feature-briefs|business|meaning|symbol)/.test(url.pathname)) return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ available: false, servers: [], items: [], symbols: [], counts: {}, missing: { total: 0 } }) })
      report.unexpected.push(`${request.method()} ${url.pathname}`)
      return route.fulfill({ status: 501, contentType: 'application/json', body: '{"detail":"Isolated fixture forbids production requests"}' })
    }
    return route.continue()
  })
  if (context.routeWebSocket) await context.routeWebSocket(/.*/, socket => {
    if (new URL(socket.url()).pathname.startsWith('/api/')) { report.unexpected.push('real API websocket'); socket.close(); return }
    socket.send(JSON.stringify({ type: 'connected' }))
  })
  page = await context.newPage()
  page.setDefaultTimeout(15000)
  page.on('pageerror', error => report.errors.push(error.stack || error.message))
  page.on('console', message => { if (message.type() === 'error') report.errors.push(message.text()) })
  page.on('response', response => { if (response.status() >= 400) report.errors.push(`HTTP ${response.status()} ${new URL(response.url()).pathname}`) })
  await page.goto(`${origin}/__python-hover-fixture`, { waitUntil: 'domcontentloaded', timeout: 60000 })
  await page.waitForFunction(() => !!window.pythonHoverFixture?.editor()?.getModel(), null, { timeout: 45000 })
  await page.waitForFunction(() => window.pythonHoverFixture.frames.some(frame => frame.method === 'textDocument/didOpen'))
  await page.waitForFunction(() => {const m=window.pythonHoverFixture.editor().getModel();m.tokenization.forceTokenization(m.getLineCount());return m.tokenization.hasAccurateTokensForLine(50)})
  await page.evaluate(()=>{const f=window.pythonHoverFixture;f.mountedText=f.editor().getValue()})
  if (remainingOnly) {
    report.scope='remaining-model-invalidation'
    await page.waitForFunction(()=>{const f=window.pythonHoverFixture,m=f.editor().getModel();return f.getTokenHover(m,f.position(),f.receipt)?.symbol?.purpose?.includes('显示名')})
    report.observations.beforeRemoval=await page.evaluate(()=>{const f=window.pythonHoverFixture;return f.getTokenHover(f.editor().getModel(),f.position(),f.receipt).symbol})
    await page.evaluate(()=>{const f=window.pythonHoverFixture;f.editor().getModel().setValue(f.mountedText.replace('# 频率 -> (显示名, 备份 cron 时间, 同步 cron 时间)',''))})
    const changed=await page.evaluate(()=>{const f=window.pythonHoverFixture,m=f.editor().getModel();m.tokenization.forceTokenization(m.getLineCount());return{symbol:f.getTokenHover(m,f.position(),f.receipt)?.symbol,saves:f.saves.length}})
    assert.equal(changed.symbol.purpose,undefined)
    assert.equal(changed.symbol.type,'dict[str, Unknown]')
    assert.equal(changed.saves,0)
    report.observations.afterRemoval=changed.symbol
    report.checks.push('Real Monaco model edit removes the old comment purpose while preserving the captured type; no save')
    assert.deepEqual(report.errors,[]);assert.deepEqual(report.unexpected,[])
    report.passed=true
  } else {
  const native = () => page.locator('.monaco-resizable-hover:visible').last()
  const drawer = () => page.getByRole('complementary', { name: '代码完整说明' })
  const position = async occurrence => page.evaluate(occurrence => {const f=window.pythonHoverFixture,e=f.editor(),p=f.position(occurrence);e.setPosition(p);e.revealPositionInCenter(p);e.focus()}, occurrence)
  const hover = async (occurrence=0) => {await page.keyboard.press('Escape');await page.mouse.move(5,5);await position(occurrence);await page.waitForTimeout(120);await page.evaluate(()=>window.pythonHoverFixture.editor().getAction('editor.action.showHover').run());await native().waitFor();await page.waitForTimeout(120);return native().innerText()}
  const shot = async name => {const target=path.join(output,name+'.png');await page.screenshot({path:target,fullPage:true});report.screenshots.push(target)}
  stage = 'declaration'
  const declaration = await hover()
  report.observations.declaration = declaration
  assert.match(declaration, /SCHEDULES/)
  assert.match(declaration, /变量|常量/)
  assert.match(declaration, /dict/)
  assert.match(declaration, /字典/)
  assert.match(declaration, /频率|备份|显示名/)
  assert.equal(await native().locator('.markdown-hover').count(), 1)
  await shot('01-schedules-hover-desktop')
  report.checks.push('Real Pyright constant receipt shows variable category, dict type and source-based Chinese explanation in one native card')
  stage = 'full-reader'
  await page.keyboard.press('Escape');await position(0);await page.waitForTimeout(100);await page.keyboard.press('Control+q');await drawer().waitFor()
  await page.waitForFunction(()=>document.querySelector('.documentation-body')?.getAttribute('aria-busy')==='false')
  const full = await drawer().innerText();report.observations.full=full
  assert.match(full,/dict/);assert.match(full,/频率|备份|显示名/)
  const provenance=drawer().locator('summary').filter({hasText:'来源与参考'})
  if(await provenance.count())await provenance.click()
  assert.match(await drawer().innerText(),/注释/)
  await shot('02-schedules-full-desktop')
  report.checks.push('Ctrl+Q retains complete captured type/signature and Chinese source explanation')
  stage='narrow'
  await page.setViewportSize({width:390,height:844});await page.waitForTimeout(120)
  const bounds=await drawer().evaluate(el=>{const r=el.getBoundingClientRect();return{x:r.x,right:r.right,bottom:r.bottom,width:innerWidth,height:innerHeight}})
  assert.ok(bounds.x>=-1&&bounds.right<=bounds.width+1&&bounds.bottom<=bounds.height+1,JSON.stringify(bounds))
  await shot('03-schedules-full-390')
  report.checks.push('390px full explanation stays inside viewport')
  await page.setViewportSize({width:1440,height:900})
  stage='reference'
  const reference=await hover(1);report.observations.reference=reference
  assert.match(reference,/dict/);assert.match(reference,/字典/)
  assert.doesNotMatch(reference,/显示名|备份 cron/)
  report.checks.push('References retain type explanation without borrowing a same-named declaration comment')
  stage='unsaved-draft'
  assert.equal(await page.evaluate(()=>window.pythonHoverFixture.editor().getValue()===window.pythonHoverFixture.mountedText),true)
  assert.equal(await page.evaluate(()=>window.pythonHoverFixture.saves.length),0)
  report.checks.push('Hover/full reader preserve the unsaved fixture text without saving')
  stage='edit-invalidates-comment'
  await page.keyboard.press('Escape')
  await page.evaluate(()=>{const f=window.pythonHoverFixture;f.editor().getModel().setValue(f.source.replace('# 频率 -> (显示名, 备份 cron 时间, 同步 cron 时间)',''))})
  const edited=await hover();report.observations.afterCommentRemoval=edited
  assert.match(edited,/dict/);assert.doesNotMatch(edited,/显示名|备份 cron/)
  assert.equal(await page.evaluate(()=>window.pythonHoverFixture.saves.length),0)
  report.checks.push('Removing the declaration comment immediately invalidates its purpose without saving the draft')
  assert.deepEqual(report.errors,[]);assert.deepEqual(report.unexpected,[])
  report.passed=true
  }
} catch(error) {
  report.failure={stage,message:error.message,stack:error.stack}
  if(page)await page.screenshot({path:path.join(output,'failure.png'),fullPage:true}).catch(()=>{})
  process.exitCode=1
} finally {
  if(page){
    report.frames=await page.evaluate(()=>window.pythonHoverFixture?.frames).catch(()=>[])
    report.diagnostic=await page.evaluate(()=>{const f=window.pythonHoverFixture,m=f?.editor()?.getModel();return m?{local:f.getTokenHover(m,f.position()),direct:f.getTokenHover(m,f.position(),f.receipt),socketDocs:f.sockets.map(s=>[...s.docs.keys()]),messages:f.messages,hoverResults:f.hoverResults,hoverErrors:f.hoverErrors}:null}).catch(()=>null)
  }
  await browser.close()
  fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(report,null,2))
  console.log(JSON.stringify({passed:report.passed,checks:report.checks.length,error:report.failure?.message,errorCount:report.errors.length,unexpected:report.unexpected,report:path.join(output,'report.json')},null,2))
}
