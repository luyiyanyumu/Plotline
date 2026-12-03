import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// Real Vue/EditorPane/Monaco, isolated model-output fixtures. All API requests
// are intercepted; no project, model, filesystem-save, or terminal API is used.
const pw = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
const playwright = pw.default || pw
const base = process.argv[2] || 'http://127.0.0.1:5189'
const origin = new URL(base).origin
const output = path.resolve(process.argv[3] || fileURLToPath(new URL('../.tmp/ai-inline-browser', import.meta.url)))
fs.mkdirSync(output, { recursive: true })
const checks = [], screenshots = [], errors = [], unexpected = [], apiRequests = []
let page, failure, stage = 'launch'
const phase = name => { stage = name; console.log(`[inline fixture] ${name}`) }
// Use the same optimized Vue module identity as Vite's SFC compiler. Loading
// an unversioned second Vue runtime would make component lifecycle hooks inert.
const componentModule = await (await fetch(`${origin}/src/components/code/EditorPane.vue`)).text()
const vueImport = componentModule.match(/from\s+["']([^"']*\/vue\.js\?[^"']+)["']/)?.[1]
assert.ok(vueImport, 'Vite must expose the real component Vue runtime')

const html = `<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"><link rel="icon" href="data:,"><title>AI行内补全隔离验收</title>
<style>html,body,#app{height:100%;margin:0}#app{display:flex;flex-direction:column}.fixture-title{height:42px;flex:none;display:flex;align-items:center;gap:12px;padding:0 14px;border-bottom:1px solid var(--border);font:13px system-ui;color:var(--muted)}.fixture-title strong{color:var(--text)}.fixture-body{display:flex;flex:1;min-height:0}.fixture-body>.pane{height:100%;width:100%}.fixture-title small{margin-left:auto}@media(max-width:500px){.fixture-title small{display:none}}</style></head><body><div id="app"></div>
<script type="module">
import {createApp,h,reactive,ref,nextTick} from '${vueImport}';
import EditorPane from '/src/components/code/EditorPane.vue';
import {ensureMonaco} from '/src/lib/monacoSetup.js';
import '/src/style.css';
const state=reactive({file:{path:'src/example.js',lang:'javascript',text:'const answer = ',sha1:'fixture-baseline',start_line:1},enabled:true,readonly:false,context:'fixture-model:revision-1'});
const pane=ref(null), calls=[], changes=[], saves=[], statuses=[], toggles=[];
let sequence=0, mode='auto', responseText='2;\\nconsole.log(answer);';
const gates=new Map();
function requestAiCompletion(payload,{signal}){const id=++sequence;const call={id,payload,context:state.context,aborted:signal.aborted};calls.push(call);signal.addEventListener('abort',()=>{call.aborted=true},{once:true});if(mode==='hold')return new Promise(resolve=>gates.set(id,resolve));return Promise.resolve({text:responseText});}
const app=createApp({render:()=>h('div',{style:'height:100%;display:flex;flex-direction:column'},[h('header',{class:'fixture-title'},[h('strong','AI行内补全'),h('span','真实编辑器 · 模拟模型回执'),h('small','Tab接受 / Esc取消 / Alt+\\ 手动触发')]),h('main',{class:'fixture-body'},[h(EditorPane,{ref:pane,file:state.file,documentKey:state.file.path,projectId:'inline-fixture-project',sessionId:'inline-fixture-session',tree:'main',readonly:state.readonly,compactToolbar:true,aiCompletionEnabled:state.enabled,aiCompletionContext:state.context,requestAiCompletion,lspServer:{available:false,hint:'隔离测试不连接语言服务器'},onChange:value=>changes.push(value),onSave:value=>saves.push(value),onToggleAiCompletion:value=>{toggles.push(value);state.enabled=value},onAiCompletionStatus:value=>statuses.push(value)})])])});
app.mount('#app');
const editor=()=>ensureMonaco().editor.getEditors().find(item=>item.getDomNode()?.isConnected);
window.inlineFixture={state,calls,changes,saves,statuses,toggles,editor,monaco:()=>ensureMonaco(),
  async reset(text,path='src/example-'+(++sequence)+'.js'){state.enabled=false;await nextTick();mode='auto';responseText='';state.readonly=false;state.context='fixture-model:revision-1';state.file={path,lang:'javascript',text,sha1:'fixture-'+sequence,start_line:1};await nextTick();state.enabled=true;await nextTick();},
  configure(options){if(options.mode)mode=options.mode;if(options.text!==undefined)responseText=options.text;},
  resolve(id,text){const resolve=gates.get(id);if(!resolve)throw Error('Unknown gate '+id);gates.delete(id);resolve({text});},
  snapshot(){return pane.value?.snapshot()},
  text(){return editor()?.getValue()},
  focusEnd(){const current=editor();const model=current.getModel();current.setPosition(model.getPositionAt(model.getValueLength()));current.focus()},
  addNormalProvider(){return ensureMonaco().languages.registerCompletionItemProvider('javascript',{provideCompletionItems(model,position){const word=model.getWordUntilPosition(position);return{suggestions:[{label:'fixtureNormal',insertText:'fixtureNormal',sortText:'00000',preselect:true,kind:ensureMonaco().languages.CompletionItemKind.Function,range:{startLineNumber:position.lineNumber,endLineNumber:position.lineNumber,startColumn:word.startColumn,endColumn:word.endColumn}}]}}})},
};
</script></body></html>`
fs.writeFileSync(path.join(output, 'fixture.html'), html)
const browser = await playwright.chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true,
  args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests'] })
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })
  await context.addInitScript(() => { Error.stackTraceLimit=50 })
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== origin) { unexpected.push(`${request.method()} external ${url.origin}${url.pathname}`); return route.abort() }
    if (url.pathname === '/__inline-fixture') return route.fulfill({ status: 200, contentType: 'text/html', body: html })
    if (url.pathname.startsWith('/api/') || url.pathname === '/healthz') {
      apiRequests.push(`${request.method()} ${url.pathname}`)
      // Editor optional language/meaning probes have harmless explicit fixtures.
      if (request.method() === 'GET' && /\/(lsp|language|diagnostics|feature-briefs|business|meaning|symbol)/.test(url.pathname)) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ available: false, servers: [], items: [], symbols: [], counts: {}, missing: { total: 0 } }) })
      }
      unexpected.push(`${request.method()} ${url.pathname}`)
      return route.fulfill({ status: 501, contentType: 'application/json', body: JSON.stringify({ detail: 'Uncovered isolated inline fixture API; production requests are forbidden.' }) })
    }
    return route.continue()
  })
  if (context.routeWebSocket) await context.routeWebSocket(/\/api\//, socket => { unexpected.push('API WebSocket'); socket.close() })
  page = await context.newPage()
  page.setDefaultTimeout(12000)
  page.on('pageerror', error => errors.push(`[${stage}] ${error.stack || error.message}`))
  page.on('console', message => { if (message.type() === 'error') errors.push(`[${stage}] ${message.text()}`) })
  page.on('response', response => { if (response.status() >= 400) errors.push(`HTTP ${response.status()} ${new URL(response.url()).pathname}`) })
  phase('mount real Vue and Monaco')
  await page.goto(`${origin}/__inline-fixture`)
  await page.waitForFunction(() => !!window.inlineFixture?.editor()?.getModel())
  const ghostText = () => page.evaluate(() => [...document.querySelectorAll('[class*="ghost-text"]')].map(el => el.textContent).join(''))
  const waitGhost = text => page.waitForFunction(value => [...document.querySelectorAll('[class*="ghost-text"]')].map(el=>el.textContent).join('').includes(value), text)
  const value = async () => (await page.evaluate(() => window.inlineFixture.text())).replace(/\r\n/g,'\n')
  const calls = () => page.evaluate(() => window.inlineFixture.calls.length)
  async function reset(text, name) {
    await page.evaluate(({text,name}) => window.inlineFixture.reset(text, `src/${name}.js`), {text,name})
    await page.waitForFunction(name => window.inlineFixture.editor()?.getModel()?.uri.path.endsWith(`/${name}.js`), name)
    await page.evaluate(() => window.inlineFixture.focusEnd())
    await page.waitForTimeout(150)
  }
  async function manual(text, mode='auto') {
    await page.evaluate(({text,mode}) => { window.inlineFixture.configure({text,mode}); window.inlineFixture.focusEnd() }, {text,mode})
    const count = await calls()
    await page.keyboard.press('Alt+Backslash')
    await page.waitForFunction(before => window.inlineFixture.calls.length > before, count)
    return page.evaluate(() => window.inlineFixture.calls.at(-1).id)
  }
  async function screenshot(name) { const file = path.join(output, `${name}.png`); await page.screenshot({path:file,fullPage:true}); screenshots.push(file) }

  phase('typing shows gray multi-line suggestion; Tab edits only undoable buffer')
  await reset('const answer = ', 'typing')
  await page.evaluate(() => window.inlineFixture.configure({text:'2;\nconsole.log(answer);'}))
  await page.keyboard.type('4')
  await page.waitForTimeout(1800)
  if (!(await calls())) {
    console.log('[inline diagnostics]',JSON.stringify(await page.evaluate(()=>({
      inlineOptions:window.inlineFixture.editor().getRawOptions().inlineSuggest,
      nativeAction:!!window.inlineFixture.editor().getAction('editor.action.inlineSuggest.trigger'),
      textFocus:window.inlineFixture.editor().hasTextFocus(),statuses:window.inlineFixture.statuses,
    }))))
    await manual('2;\nconsole.log(answer);')
    await waitGhost('console.log(answer)')
    throw new Error('Automatic typing did not request a completion; manual completion did work. See diagnostics.')
  }
  await waitGhost('console.log(answer)')
  assert.equal(await value(), 'const answer = 4')
  await screenshot('01-desktop-gray-multiline')
  await page.keyboard.press('Tab')
  assert.equal(await value(), 'const answer = 42;\nconsole.log(answer);')
  assert.equal(await page.evaluate(() => window.inlineFixture.saves.length), 0)
  await page.keyboard.press('Control+z')
  assert.equal(await value(), 'const answer = 4')
  checks.push('Typing displays real ghost DOM; Tab accepts multiple lines into only the buffer; one undo restores pre-acceptance text; no save emitted')

  phase('Esc hides gray suggestion without writing')
  await reset('const cancel = ', 'escape')
  await manual('123;')
  await waitGhost('123;')
  await page.keyboard.press('Escape')
  await page.waitForTimeout(120)
  assert.equal(await value(), 'const cancel = ')
  assert.ok(!(await ghostText()).includes('123;'))
  checks.push('Alt+Backslash triggers manually and Esc cancels without modifying the model')

  for (const change of ['typing','cursor','file','model-revision']) {
    phase(`late response is discarded after ${change}`)
    await reset('const pending = ', `late-${change}`)
    const id = await manual('', 'hold')
    if (change === 'typing') await page.keyboard.type('9')
    if (change === 'cursor') await page.keyboard.press('Home')
    if (change === 'file') {
      await page.evaluate(() => { window.inlineFixture.state.file = {path:'src/new-file.js',lang:'javascript',text:'const other = 2;',sha1:'new-file',start_line:1} })
      await page.waitForFunction(() => window.inlineFixture.editor()?.getModel()?.uri.path.endsWith('/new-file.js'))
    }
    if (change === 'model-revision') await page.evaluate(() => { window.inlineFixture.state.context='fixture-model:revision-2' })
    await page.evaluate(({id,change}) => window.inlineFixture.resolve(id, `STALE_${change.replaceAll('-','_')}`), {id,change})
    await page.waitForTimeout(200)
    assert.ok(!(await ghostText()).includes('STALE_'))
    assert.ok(!(await value()).includes('STALE_'))
    assert.equal(await page.evaluate(id => window.inlineFixture.calls.find(call=>call.id===id).aborted, id), true)
    checks.push(`Late model response discarded and request aborted after ${change}`)
  }

  phase('read-only clears visible ghost and prevents request or acceptance')
  await reset('const locked = ', 'readonly')
  await manual('LOCKED_INSERT;')
  await waitGhost('LOCKED_INSERT')
  await page.evaluate(() => { window.inlineFixture.state.readonly=true })
  await page.waitForTimeout(100)
  const readonlyCalls = await calls(), beforeReadonly = await value()
  await page.keyboard.press('Tab'); await page.keyboard.press('Alt+Backslash')
  await page.waitForTimeout(900)
  assert.equal(await calls(), readonlyCalls)
  assert.equal(await value(), beforeReadonly)
  assert.ok(!(await ghostText()).includes('LOCKED_INSERT'))
  assert.equal(await page.getByRole('button',{name:'AI行内补全',exact:true}).isDisabled(),true)
  checks.push('Read-only mode clears ghost, disables the control, makes no request and cannot accept a completion')

  phase('turning off through actual toolbar cancels in-flight request')
  await reset('const disabled = ', 'disabled')
  const disabledId=await manual('', 'hold')
  const toggle=page.getByRole('button',{name:'AI行内补全',exact:true})
  await toggle.click()
  assert.equal(await toggle.getAttribute('aria-pressed'),'false')
  await page.evaluate(id => window.inlineFixture.resolve(id,'DISABLED_INSERT;'),disabledId)
  await page.evaluate(() => window.inlineFixture.focusEnd())
  const disabledCalls=await calls()
  await page.keyboard.press('Alt+Backslash'); await page.waitForTimeout(900)
  assert.equal(await calls(),disabledCalls)
  assert.equal(await page.evaluate(id => window.inlineFixture.calls.find(call=>call.id===id).aborted,disabledId),true)
  assert.equal(await value(),'const disabled = ')
  checks.push('Toolbar off cancels the pending request and prevents later requests or stale acceptance')

  phase('Chinese IME composition does not request while composing')
  await reset('const 中文 = ', 'ime')
  await page.evaluate(() => window.inlineFixture.configure({mode:'hold'}))
  const imeBefore=await calls(), cdp=await context.newCDPSession(page)
  await cdp.send('Input.imeSetComposition',{text:'中',selectionStart:1,selectionEnd:1})
  await page.waitForTimeout(1000)
  assert.equal(await calls(),imeBefore)
  await cdp.send('Input.imeSetComposition',{text:'中文',selectionStart:2,selectionEnd:2})
  await page.waitForTimeout(900)
  assert.equal(await calls(),imeBefore)
  await cdp.send('Input.insertText',{text:'中文'})
  await page.keyboard.press('Escape')
  checks.push('Real Chromium IME composition updates do not start AI requests during pre-edit')

  phase('Ctrl+Space ordinary suggestions retain Tab priority')
  await reset('const ordinary = ', 'ordinary')
  await manual('AI_INLINE_VALUE;')
  await waitGhost('AI_INLINE_VALUE')
  await page.evaluate(() => { window.inlineFixture.normalProvider=window.inlineFixture.addNormalProvider() })
  await page.keyboard.press('Control+Space')
  await page.locator('.suggest-widget.visible').waitFor({state:'visible'})
  await page.getByText('fixtureNormal',{exact:true}).first().waitFor({state:'visible'})
  await screenshot('02-desktop-normal-suggestions')
  await page.keyboard.press('Tab')
  assert.equal(await value(),'const ordinary = fixtureNormal')
  assert.ok(!(await value()).includes('AI_INLINE_VALUE'))
  checks.push('Ctrl+Space opens ordinary Monaco suggestions and Tab accepts the normal item rather than AI ghost text')

  phase('390px toolbar remains visible and clickable')
  await page.setViewportSize({width:390,height:844})
  await reset('const mobile = ', 'mobile')
  const mobileToggle=page.getByRole('button',{name:'AI行内补全',exact:true})
  const box=await mobileToggle.boundingBox()
  assert.ok(box && box.x>=0 && box.x+box.width<=391 && box.height>=20)
  await mobileToggle.click()
  assert.equal(await mobileToggle.getAttribute('aria-pressed'),'false')
  await mobileToggle.click()
  assert.equal(await mobileToggle.getAttribute('aria-pressed'),'true')
  await manual('42;')
  await waitGhost('42;')
  await screenshot('03-mobile-gray-and-toggle')
  checks.push('390px real toolbar AI control stays inside viewport and toggles both directions; ghost suggestion remains visible')
  assert.equal(await page.evaluate(() => window.inlineFixture.saves.length),0)
  assert.deepEqual(unexpected,[])
  assert.equal(errors.length,0,`Unexpected runtime errors: ${errors.length}; first: ${errors[0]?.slice(0,300) || ''}`)
} catch(error) {
  failure={stage,message:error.message,stack:error.stack}
  if(page) { try{await page.screenshot({path:path.join(output,'failure.png'),fullPage:true})}catch{} }
} finally {
  if(page) { try { fs.writeFileSync(path.join(output,'browser-state.json'),JSON.stringify(await page.evaluate(()=>({calls:window.inlineFixture?.calls,statuses:window.inlineFixture?.statuses,text:window.inlineFixture?.text?.(),ghostNodes:[...document.querySelectorAll('[class*="ghost"]')].map(el=>({class:el.className,text:el.textContent,html:el.outerHTML.slice(0,400)}))})),null,2)) }catch{} }
  await browser.close()
  const report={passed:!failure,stage,checks,screenshots,errors,unexpected,apiRequests,failure,realModelRequests:0,realProjectWrites:0}
  fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(report,null,2))
  console.log(JSON.stringify({...report,errors:errors.map(error=>error.split('\n')[0]),failure:failure?{stage:failure.stage,message:failure.message}:null},null,2))
}
if(failure) process.exitCode=1
