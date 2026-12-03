import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// Exercise the actual Vue editor, Monaco tokenizer, composite hover provider
// and LspClient. Every API and WebSocket response is isolated fixture data;
// this verifier never opens a real project, writes source or calls a model.
const origin = new URL(process.argv[2] || 'http://127.0.0.1:5189').origin
const output = path.resolve(process.argv[3] || fileURLToPath(new URL('../.tmp/multilanguage-hover-browser', import.meta.url)))
const builtinOnly = process.argv.includes('--builtin-only')
const remainingOnly = process.argv.includes('--remaining') || builtinOnly
fs.mkdirSync(output, { recursive: true })
const pw = await import(process.env.PLAYWRIGHT_CORE_PATH || 'playwright-core')
const component = await (await fetch(`${origin}/src/components/code/EditorPane.vue`)).text()
// SFCs and the fixture must share Vite's exact optimized Vue identity.
const vue = component.match(/from\s+["']([^"']*\/vue\.js\?[^"']+)["']/)?.[1]
assert.ok(vue, 'The real EditorPane must expose its optimized Vue import')
const cases = [
  { lang: 'python', extension: 'py', text: 'def hello(value):\n    return value == 1\n', keyword: 'return', operator: '==' },
  { lang: 'javascript', extension: 'js', text: 'const value = maybe ?? 1;\n', keyword: 'const', operator: '??' },
  { lang: 'typescript', extension: 'ts', text: 'const value: number = maybe ?? 1;\n', keyword: 'const', operator: '??' },
  { lang: 'go', extension: 'go', text: 'func hello(value int) bool {\n    return value == 1\n}\n', keyword: 'func', operator: '==' },
  { lang: 'rust', extension: 'rs', text: 'fn hello(value: i32) -> i32 {\n    return value + 1;\n}\n', keyword: 'fn', operator: '->' },
  { lang: 'c', extension: 'c', text: 'int hello(int value) {\n    return value == 1;\n}\n', keyword: 'return', operator: '==' },
  { lang: 'cpp', extension: 'cpp', text: 'int hello(int value) {\n    return value == 1;\n}\n', keyword: 'return', operator: '==' },
  { lang: 'csharp', extension: 'cs', text: 'public bool Hello(int value) { return value == 1; }\n', keyword: 'public', operator: '==' },
  { lang: 'php', extension: 'php', text: '<?php\nfunction hello($value) { return $value === 1; }\n', keyword: 'function', operator: '===' },
  { lang: 'ruby', extension: 'rb', text: 'def hello(value)\n    return value == 1\nend\n', keyword: 'def', operator: '==' },
  { lang: 'kotlin', extension: 'kt', text: 'fun hello(value: Int): Boolean {\n    return value == 1\n}\n', keyword: 'fun', operator: '==' },
  { lang: 'swift', extension: 'swift', text: 'func hello(_ value: Int) -> Int {\n    return value + 1\n}\n', keyword: 'func', operator: '->' },
  { lang: 'dart', extension: 'dart', text: 'bool hello(int value) { return value == 1; }\n', keyword: 'return', operator: '==' },
  { lang: 'lua', extension: 'lua', text: 'local function hello(value)\n    return value ~= 1\nend\n', keyword: 'local', operator: '~=' },
  { lang: 'shell', extension: 'sh', text: 'if [ "$value" -eq 1 ]; then\n    echo "$value" | cat\nfi\n', keyword: 'if' },
  { lang: 'powershell', extension: 'ps1', text: 'function Hello {\n    if ($value -eq 1) { return $value }\n}\n', keyword: 'function' },
  { lang: 'sql', extension: 'sql', text: 'SELECT name FROM people WHERE count <> 1;\n', keyword: 'SELECT', operator: '<>' },
]
const semanticCases = [
  { lang: 'python', extension: 'py', text: 'def inspect_session(user_id: str, limit: int) -> dict[str, int]:\n    return {}\n', word: 'inspect_session', signature: 'def inspect_session(user_id: str, limit: int) -> dict[str, int]', category: '函数', expected: ['user_id', 'str', 'limit', 'int', 'dict[str, int]'] },
  { lang: 'typescript', extension: 'ts', text: 'function inspectSession(userId: string, limit: number): Promise<string[]> { return Promise.resolve([]); }\n', word: 'inspectSession', signature: 'function inspectSession(userId: string, limit: number): Promise<string[]>', category: '函数', expected: ['userId', 'string', 'limit', 'number', 'Promise<string[]>'] },
  { lang: 'csharp', extension: 'cs', text: 'public class SessionService { public Task<string> InspectSession(string userId, int limit) { return null; } }\n', word: 'InspectSession', signature: 'public Task<string> SessionService.InspectSession(string userId, int limit)', category: '方法', expected: ['userId', 'string', 'limit', 'int', 'Task<string>'] },
]
const builtinCases = [
  { lang: 'typescript', extension: 'ts', text: 'const words = ["hello"];\nwords.map(word => word.length);\n', word: 'map', expected: 'callback',
    localApi: '回调函数', reference: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/Array/map' },
  { lang: 'javascript', extension: 'js', text: 'const query = new URLSearchParams("size=50");\n', word: 'URLSearchParams', expected: 'utility methods',
    localApi: '查询字符串', reference: 'https://developer.mozilla.org/zh-CN/docs/Web/API/URLSearchParams' },
  { lang: 'typescript', extension: 'ts', text: '/** Returns a named game board. */\nfunction map() { return "forest"; }\nmap();\n',
    word: 'map', expected: 'Returns a named game board.', excludesLocalApi: '回调函数' },
  { lang: 'typescript', extension: 'ts', text: '/** Adds two values. ORIGINAL_BUILTIN_JSDOC_71ac */\nfunction sumValues(left: number, right: number): number { return left + right; }\nconst total = sumValues(1, 2);\n', word: 'sumValues', expected: 'ORIGINAL_BUILTIN_JSDOC_71ac' },
  { lang: 'javascript', extension: 'js', text: '/**\n * Adds two values. ORIGINAL_BUILTIN_JS_52ac\n * @param {number} left\n * @param {number} right\n * @returns {number}\n */\nfunction sumJs(left, right) { return left + right; }\nconst total = sumJs(1, 2);\n', word: 'sumJs', expected: 'ORIGINAL_BUILTIN_JS_52ac' },
  { lang: 'css', extension: 'css', text: '.sample {\n    display: flex;\n    color: #334155;\n}\n', word: 'display', expected: 'display' },
  { lang: 'html', extension: 'html', text: '<section><button type="button">Save</button></section>\n', word: 'button', expected: 'button' },
]
const exclusions = [
  { lang: 'python', extension: 'py', text: 'value = """\nreturn +\n"""\n', word: 'return' },
  { lang: 'javascript', extension: 'js', text: 'const value = `\nreturn +\n`;\n', word: 'return' },
  { lang: 'cpp', extension: 'cpp', text: '/*\nreturn +\n*/\n', word: 'return' },
  { lang: 'rust', extension: 'rs', text: 'let value = r#"\nreturn +\n"#;\n', word: 'return' },
  { lang: 'kotlin', extension: 'kt', text: 'val value = """\nreturn +\n"""\n', word: 'return' },
  { lang: 'lua', extension: 'lua', text: '--[[\nreturn +\n]]\n', word: 'return' },
  { lang: 'shell', extension: 'sh', text: 'value="\nif | return\n"\n', word: 'return' },
  { lang: 'powershell', extension: 'ps1', text: '$value = @"\nreturn -eq\n"@\n', word: 'return' },
  { lang: 'sql', extension: 'sql', text: '/*\nSELECT >=\n*/\n', word: 'SELECT' },
]
const fixtureData = { cases, semanticCases, builtinCases, exclusions }
const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="data:,"><title>多语言悬停隔离验收</title><style>
html,body,#app{height:100%;margin:0;overflow:hidden}.fixture{height:100%;display:flex;flex-direction:column;min-width:0}.fixture-head{height:42px;display:flex;align-items:center;gap:14px;padding:0 14px;border-bottom:1px solid var(--border);font:13px system-ui;flex:none}.fixture-head strong{color:var(--text)}.fixture-head span{color:var(--muted)}.fixture-head small{margin-left:auto;color:var(--muted)}.fixture-body{display:flex;flex:1;min-height:0;min-width:0}.fixture-main{display:flex;flex:1;min-width:0;padding:12px}.fixture-main>.pane{width:100%;height:100%;border:1px solid var(--border);border-radius:8px;overflow:hidden}.fixture-side{width:250px;flex:none;border-left:1px solid var(--border);padding:18px;box-sizing:border-box;font:13px/1.7 system-ui;color:var(--muted);background:var(--panel)}.fixture-side strong{color:var(--text)}@media(max-width:900px){.fixture-side{display:none}.fixture-head small{display:none}.fixture-main{padding:6px}.fixture-head{gap:8px;font-size:12px;padding:0 10px}}
</style></head><body><div id="app"></div><script type="module">
import {createApp,h,reactive,ref,computed,nextTick} from '${vue}';
import EditorPane from '/src/components/code/EditorPane.vue';
import {ensureMonaco} from '/src/lib/monacoSetup.js';
import {getTokenHover} from '/src/lib/tokenHover.js';
import * as syntax from '/src/lib/languageSyntaxDocumentation.js';
import '/src/style.css';
const data=${JSON.stringify(fixtureData).replaceAll('<', '\\u003c')};
const state=reactive({selected:data.cases[0],generation:0,lsp:false,translation:'ready',hoverCapability:true});
const fixture=window.hoverFixture={data,state,frames:[],sockets:[],changes:[],saves:[],unknownSockets:[],nextTick};
const pane=ref(null),file=computed(()=>{const c=state.selected,path='fixture/'+c.lang+'-'+state.generation+'.'+c.extension;return{path,lang:c.lang,text:c.text,uri:'file:///E:/isolated-multilanguage-hover/'+path,sha1:'fixture-'+state.generation,total_lines:c.text.split('\\n').length,editable:true,size:c.text.length}});
const servers=computed(()=>state.lsp?[{id:'fixture-'+state.selected.lang,name:'隔离语言服务',languages:[state.selected.lang],state:'installed',available:true}]:[]);
function hoverResponse(text,position){const selected=state.selected;if(!selected.signature)return null;const line=text.split('\\n')[position.line]||'';const match=[...line.matchAll(/[A-Za-z_$][\\w$]*/g)].find(item=>item.index<=position.character&&position.character<item.index+item[0].length);if(match?.[0]!==selected.word)return null;const original=[{language:selected.lang,value:selected.signature},{kind:'markdown',value:'Returns the current session. ORIGINAL_HOVER_FIXTURE_9b1e'}];return{contents:state.translation==='ready'?[original[0],{kind:'markdown',value:'读取当前会话，保留用户编号与数量上限。完整说明尾标 FULL_HOVER_FIXTURE_531d'}]:original,documentation_translation:{language:'zh-CN',source:'configured-model',status:state.translation},_code_agent_original:{contents:original},range:{start:{line:position.line,character:match.index},end:{line:position.line,character:match.index+match[0].length}}}}
class FixtureSocket extends EventTarget{
 static CONNECTING=0;static OPEN=1;static CLOSING=2;static CLOSED=3;
 constructor(url){super();this.url=String(url);this.readyState=0;this.docs=new Map();this.isLsp=new URL(url,location.href).pathname.endsWith('/lsp/stream');this.capability=state.hoverCapability;fixture.sockets.push(this);if(!this.isLsp)fixture.unknownSockets.push(this.url);queueMicrotask(()=>{this.readyState=1;this.emit('open',new Event('open'));if(this.isLsp)this.message({method:'code-agent/ready',params:{server:'Fixture language service',capabilities:{hoverProvider:this.capability,textDocumentSync:{change:1,save:{includeText:true}}}}})})}
 emit(type,event){this.dispatchEvent(event);this['on'+type]?.(event)}
 message(value){if(this.readyState===1)this.emit('message',new MessageEvent('message',{data:JSON.stringify(value)}))}
 send(raw){if(!this.isLsp)return;const frame=JSON.parse(raw);fixture.frames.push(frame);const uri=frame.params?.textDocument?.uri;if(frame.method==='textDocument/didOpen')this.docs.set(uri,{...frame.params.textDocument});if(frame.method==='textDocument/didChange'){const d=this.docs.get(uri);if(d){d.text=frame.params.contentChanges[0].text;d.version=frame.params.textDocument.version}}if(frame.method==='textDocument/didClose')this.docs.delete(uri);if(frame.id===undefined)return;const text=this.docs.get(uri)?.text||'';const result=frame.method==='textDocument/hover'?hoverResponse(text,frame.params.position):null;queueMicrotask(()=>this.message({id:frame.id,result}))}
 close(){this.readyState=3;this.emit('close',new CloseEvent('close',{code:1000}))}
}
window.WebSocket=FixtureSocket;
createApp({render:()=>h('div',{class:'fixture'},[h('header',{class:'fixture-head'},[h('strong','Code-agent 悬停说明'),h('span',state.selected.lang+' · '+(state.lsp?'模拟语言服务':'本地语法说明')),h('small','真实编辑器 / 无业务请求')]),h('div',{class:'fixture-body'},[h('main',{class:'fixture-main'},[h(EditorPane,{key:state.generation,ref:pane,file:file.value,documentKey:'hover-fixture/main/'+file.value.path,documents:[{key:'hover-fixture/main/'+file.value.path,file:file.value}],projectId:'hover-fixture',sessionId:'hover-fixture-session',tree:'main',readonly:true,compactToolbar:true,lspServer:servers.value[0]||{available:false,hint:'隔离验收不连接语言服务'},languageServers:servers.value,onChange:value=>fixture.changes.push(value),onSave:value=>fixture.saves.push(value)})]),h('aside',{class:'fixture-side'},[h('strong','多语言代码说明'),h('p','鼠标停留在关键字、运算符或符号上，读取对应说明。'),h('p','Ctrl+Q 打开完整说明；语言服务缺席时，本地语法说明仍可使用。'),h('p','此页面只使用独立示例与模拟语言回执。')])])])}).mount('#app');
const editor=()=>ensureMonaco().editor.getEditors().find(e=>e.getDomNode()?.isConnected);
Object.assign(fixture,{pane,editor,currentUri:()=>file.value.uri,monaco:ensureMonaco(),getTokenHover,supported:()=>Array.from(typeof syntax.supportedSyntaxLanguages==='function'?syntax.supportedSyntaxLanguages():syntax.supportedSyntaxLanguages||[]),
 async choose(selected,{lsp=false,translation='ready',hoverCapability=true}={}){state.selected=selected;state.lsp=lsp;state.translation=translation;state.hoverCapability=hoverCapability;state.generation++;await nextTick();},
 position(word,occurrence=0){const m=editor().getModel();let at=-1;for(let i=0;i<=occurrence;i++)at=m.getValue().indexOf(word,at+1);if(at<0)throw Error('Fixture word missing: '+word);return m.getPositionAt(at+Math.floor(word.length/2))},
 localAt(word,occurrence=0){const e=editor(),m=e.getModel();m.tokenization?.forceTokenization?.(m.getLineCount());return getTokenHover(m,this.position(word,occurrence));},
 updateTranslation(status){state.translation=status;const e=editor(),uri=file.value.uri,p=e.getPosition();for(const socket of fixture.sockets)if(socket.readyState===1&&socket.docs.has(uri))socket.message({method:'code-agent/documentationUpdated',params:{uri,version:socket.docs.get(uri).version,position:{line:p.lineNumber-1,character:p.column-1},status}})},
});
</script></body></html>`
fs.writeFileSync(path.join(output, 'fixture.html'), html)
const report = { passed: false, scope:builtinOnly?'builtin-and-responsive':remainingOnly?'semantic-and-builtin':'full', checks: [], screenshots: [], measurements: {}, observations: {}, errors: [], unexpected: [], apiRequests: [], isolatedDevelopmentSockets: [], realModelRequests: 0, realProjectWrites: 0 }
let page, stage = 'launch'
function phase(value) { stage = value; console.log(`[hover fixture] ${value}`) }
const browser = await (pw.default || pw).chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true,
  args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests'] })
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce', serviceWorkers: 'block' })
  await context.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== origin) { report.unexpected.push(`${request.method()} external ${url.origin}${url.pathname}`); return route.abort() }
    if (url.pathname === '/__multilanguage-hover-fixture') return route.fulfill({ contentType: 'text/html', body: html })
    if (url.pathname.startsWith('/api/') || url.pathname === '/healthz') {
      report.apiRequests.push(`${request.method()} ${url.pathname}`)
      if (request.method() === 'GET' && /\/(lsp|language|diagnostics|feature-briefs|business|meaning|symbol)/.test(url.pathname)) return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ available: false, servers: [], items: [], symbols: [], counts: {}, missing: { total: 0 } }) })
      report.unexpected.push(`${request.method()} ${url.pathname}`)
      return route.fulfill({ status: 501, contentType: 'application/json', body: JSON.stringify({ detail: 'Production API requests are forbidden in this isolated fixture.' }) })
    }
    return route.continue()
  })
  if (context.routeWebSocket) await context.routeWebSocket(/.*/, socket => {
    const url=new URL(socket.url())
    if(url.pathname.startsWith('/api/')){report.unexpected.push('Unexpected real API WebSocket');socket.close();return}
    // Development HMR must not reload this isolated fixture while another
    // worker edits source. Keep Vite's client connected to an inert local
    // receipt; no browser error/console output is suppressed or filtered.
    report.isolatedDevelopmentSockets.push(`${url.origin}${url.pathname}`)
    socket.send(JSON.stringify({type:'connected'}))
  })
  page = await context.newPage()
  page.setDefaultTimeout(12000)
  page.on('pageerror', error => report.errors.push(`[${stage}] ${error.stack || error.message}`))
  page.on('console', message => { if (message.type() === 'error') report.errors.push(`[${stage}] ${message.text()}`) })
  page.on('response', response => { if (response.status() >= 400) report.errors.push(`HTTP ${response.status()} ${new URL(response.url()).pathname}`) })
  phase('Mount real Vue EditorPane and tokenizer')
  await page.goto(`${origin}/__multilanguage-hover-fixture`,{waitUntil:'domcontentloaded',timeout:60000})
  await page.waitForFunction(() => !!window.hoverFixture?.editor()?.getModel(),null,{timeout:45000})
  const native = () => page.locator('.monaco-resizable-hover:visible').last()
  const drawer = () => page.getByRole('complementary', { name: '代码完整说明' })
  const hoverCount = () => page.evaluate(() => window.hoverFixture.frames.filter(frame => frame.method === 'textDocument/hover').length)
  async function choose(selected, options = {}) {
    await page.keyboard.press('Escape')
    await page.mouse.move(5, 5)
    await page.evaluate(({selected,options}) => window.hoverFixture.choose(selected, options), {selected,options})
    await page.waitForFunction(({lang,text}) => { const e=window.hoverFixture.editor(); return e?.getModel()?.getLanguageId()===lang && e.getValue().replace(/\r\n/g,'\n')===text }, selected)
    await page.waitForFunction(() => {const m=window.hoverFixture.editor()?.getModel(),t=m?.tokenization;if(!m||!t)return false;t.forceTokenization?.(m.getLineCount());return t.hasTokens&&t.hasAccurateTokensForLine?.(1)})
    if (options.lsp) await page.waitForFunction(() => { const f=window.hoverFixture;return f.frames.some(frame=>frame.method==='textDocument/didOpen'&&frame.params.textDocument.uri===f.currentUri()) })
    await page.waitForTimeout(120)
  }
  async function cursor(word) {
    await page.evaluate(word => {const f=window.hoverFixture,e=f.editor(),p=f.position(word);e.setPosition(p);e.revealPositionInCenter(p);e.focus()}, word)
  }
  async function hover(word) {
    await page.keyboard.press('Escape'); await page.mouse.move(5,5); await cursor(word)
    const before = await hoverCount()
    await page.evaluate(() => window.hoverFixture.editor().getAction('editor.action.showHover').run())
    try { await native().waitFor() } catch(error) {
      report.observations.failedHover=await page.evaluate(word=>{const f=window.hoverFixture,m=f.editor().getModel(),p=f.position(word),t=m.tokenization,tk=t?.tokens?.get?.()?._tokenizer,line=m.getLineContent(p.lineNumber),state=tk?.getStartState?.(p.lineNumber),encoded=t?.getLineTokens?.(p.lineNumber);return{word,position:p,local:f.localAt(word),hasTokens:t?.hasTokens,accurate:t?.hasAccurateTokensForLine?.(p.lineNumber),cheap:t?.isCheapToTokenize?.(p.lineNumber),hasClassic:typeof tk?.tokenizationSupport?.tokenize,raw:state?tk?.tokenizationSupport?.tokenize?.(line,true,state)?.tokens:null,encoded:encoded?Array.from({length:encoded.getCount()},(_,i)=>({start:encoded.getStartOffset(i),end:encoded.getEndOffset(i),standard:encoded.getStandardTokenType(i),language:encoded.getLanguageId(i)})):null}},word)
      throw error
    }
    await page.waitForFunction(word => [...document.querySelectorAll('.monaco-resizable-hover')].some(el=>el.offsetHeight && el.textContent.includes(word)), word)
    await page.waitForTimeout(90)
    return { text: await native().innerText(), requests: (await hoverCount())-before, cards: await native().locator('.markdown-hover').count() }
  }
  async function full(word) {
    await page.keyboard.press('Escape'); await cursor(word)
    await page.keyboard.press('Control+q')
    await drawer().waitFor()
    await page.waitForFunction(() => document.querySelector('.documentation-body')?.getAttribute('aria-busy')==='false')
    return drawer().innerText()
  }
  async function geometry(label, locator = native()) {
    const value = await locator.evaluate(el => { const b=el.getBoundingClientRect(),e=document.querySelector('.editor').getBoundingClientRect();return{x:b.x,y:b.y,right:b.right,bottom:b.bottom,width:b.width,height:b.height,editorRight:e.right,viewport:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth+1} })
    report.measurements[label] = value
    assert.ok(value.x>=-1 && value.right<=value.viewport+1 && !value.overflow, JSON.stringify(value))
    assert.ok(value.right<=value.editorRight+2, `Explanation must remain in the editor: ${JSON.stringify(value)}`)
    return value
  }
  async function shot(name) {const target=path.join(output,name+'.png');await page.screenshot({path:target,fullPage:true});report.screenshots.push(target)}

  const supported = await page.evaluate(() => window.hoverFixture.supported())
  report.supportedSyntaxLanguages = supported
  if(!remainingOnly){
  for (const selected of cases) {
    phase(`${selected.lang}: keyword and operator without LSP`)
    assert.ok(supported.includes(selected.lang), `${selected.lang} must be supported by the local syntax module`)
    await choose(selected)
    for (const word of [selected.keyword, selected.operator].filter(Boolean)) {
      const result = await hover(word)
      assert.match(result.text, /作用/)
      assert.equal(result.requests, 0, `${selected.lang} ${word} must be local`)
      assert.equal(result.cards, 1, `${selected.lang} ${word} must use one application card`)
      report.observations[`${selected.lang}:${word}`] = result
    }
    report.checks.push(`${selected.lang}: real Monaco keyword/operator hover, one card, no LSP request`)
  }
  assert.deepEqual([...supported].sort(), cases.map(item=>item.lang).sort(), 'Every advertised syntax language must have a browser case')
  phase('Ctrl+Q opens complete local explanation without a server')
  await choose(cases[0]); const localFull = await full('return')
  assert.match(localFull, /作用/); assert.doesNotMatch(localFull, /未返回说明|暂不支持此操作/)
  await geometry('full-local-desktop',drawer()); await shot('01-local-full-desktop')
  report.checks.push('Real Ctrl+Q opens full Python syntax explanation with no language server')

  for (const selected of exclusions) {
    phase(`${selected.lang}: suppress syntax inside multiline string/comment`)
    await choose(selected)
    const result = await page.evaluate(word => window.hoverFixture.localAt(word), selected.word)
    assert.equal(result,null,`${selected.lang} multiline string/comment cannot become a syntax explanation: ${JSON.stringify(result?.symbol)}`)
    report.checks.push(`${selected.lang}: real tokenizer excludes multiline string/comment syntax`)
  }
  }

  for (const selected of builtinOnly?[]:semanticCases) {
    phase(`${selected.lang}: actual LspClient typed symbol projection`)
    await choose(selected,{lsp:true})
    const result = await hover(selected.word)
    assert.match(result.text,new RegExp(selected.category)); assert.match(result.text,/读取当前会话/)
    assert.match(result.text,/参数/); assert.match(result.text,/返回类型/)
    for (const expected of selected.expected) assert.ok(result.text.includes(expected),`Missing ${expected} in ${selected.lang} quick hover: ${result.text}`)
    assert.equal(result.requests,1,`${selected.lang} must issue exactly one hover request`)
    assert.equal(result.cards,1,`${selected.lang} must render only one application card`)
    report.observations[`${selected.lang}:symbol`]=result
    const fullText=await full(selected.word)
    assert.match(fullText,/FULL_HOVER_FIXTURE_531d/)
    for(const expected of selected.expected)assert.ok(fullText.includes(expected),`Missing full ${expected}`)
    report.checks.push(`${selected.lang}: one real LspClient request/card; typed parameters and return retained in quick/full documentation`)
  }
  for(const selected of builtinCases){
    phase(`${selected.lang}: offline builtin worker hover for ${selected.word}`)
    await choose(selected)
    const result=await hover(selected.word)
    assert.equal(result.cards,1,`${selected.lang} ${selected.word}: native and application cards cannot duplicate`)
    assert.equal(result.requests,0,'Builtin workers must not use an external LSP')
    report.observations[`builtin:${selected.lang}:${selected.word}`]=result
    const complete=await full(selected.word)
    if(selected.localApi){
      assert.ok(result.text.includes(selected.localApi),'Builtin hover must show the Chinese API summary while offline')
      assert.ok(complete.includes(selected.localApi),'Ctrl+Q must include the same Chinese API summary')
      assert.ok(await drawer().locator(`a[href="${selected.reference}"]`).count(),'Ctrl+Q must link to the official API reference')
    }
    if(selected.excludesLocalApi){
      assert.ok(!result.text.includes(selected.excludesLocalApi),'A project symbol must not inherit the standard API summary by name')
      assert.ok(!complete.includes(selected.excludesLocalApi),'The full view must not inherit unrelated API documentation')
    }
    assert.equal(await drawer().locator('.documentation-translation-retry').count(),0,'Offline builtin documentation must not offer an impossible model-translation retry')
    const original=drawer().getByRole('button',{name:'原文',exact:true})
    if(await original.count())await original.click()
    assert.ok((await drawer().innerText()).toLowerCase().includes(selected.expected.toLowerCase()),`Builtin complete receipt must retain ${selected.expected}`)
    report.checks.push(`${selected.lang}: real builtin ${selected.word} hover uses one application card and Ctrl+Q retains its complete/original receipt without external LSP or impossible translation retry`)
  }
  phase('Diagnostics-only LSP does not disable local hover or Ctrl+Q')
  await choose(cases[0],{lsp:true,hoverCapability:false})
  const withoutHover=await hover('return');assert.equal(withoutHover.requests,0);assert.equal(withoutHover.cards,1)
  assert.match(await full('return'),/作用/)
  report.checks.push('A connected diagnostics-only language server preserves local hover and Ctrl+Q')

  phase('Pending translation retains status and opt-in original')
  await choose(semanticCases[0],{lsp:true,translation:'pending'})
  const pending=await hover('inspect_session')
  assert.match(pending.text,/正在翻译|翻译中/);assert.doesNotMatch(pending.text,/Returns the current|ORIGINAL_HOVER_FIXTURE/)
  assert.equal(pending.requests,1);assert.equal(pending.cards,1)
  const pendingFull=await full('inspect_session');assert.match(pendingFull,/正在翻译|翻译中/)
  await drawer().getByRole('button',{name:'原文',exact:true}).click()
  assert.match(await drawer().innerText(),/ORIGINAL_HOVER_FIXTURE_9b1e/)
  await geometry('full-pending-desktop',drawer());await shot('02-pending-original-desktop')
  await page.evaluate(()=>window.hoverFixture.updateTranslation('ready'))
  await drawer().getByRole('button',{name:'中文说明',exact:true}).click()
  await page.waitForFunction(()=>document.querySelector('.documentation-body')?.textContent.includes('FULL_HOVER_FIXTURE_531d'))
  report.checks.push('Pending translation hides untranslated prose in quick view, preserves original in full view and updates when the model receipt becomes ready')

  phase('1440px and 390px quick/full explanations remain bounded')
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:width===390?844:900})
    await choose(semanticCases[1],{lsp:true})
    const result=await hover('inspectSession');assert.equal(result.cards,1);await geometry('typed-hover-'+width);await shot('03-typed-hover-'+width)
    await full('inspectSession');await geometry('typed-full-'+width,drawer());await shot('04-typed-full-'+width)
  }
  report.checks.push('1440px and 390px quick/full explanation geometry stays inside the editor and viewport')
  const writes=await page.evaluate(()=>({changes:window.hoverFixture.changes.length,saves:window.hoverFixture.saves.length,unknown:window.hoverFixture.unknownSockets}))
  assert.equal(writes.changes,0);assert.equal(writes.saves,0);assert.deepEqual(writes.unknown,[])
  assert.deepEqual(report.errors,[]);assert.deepEqual(report.unexpected,[])
  report.checks.push('No editor change/save, model request, real project access, external request or console/page error')
  report.passed=true
}catch(error){
  report.failure={stage,message:error.message,stack:error.stack}
  if(page)await page.screenshot({path:path.join(output,'failure.png'),fullPage:true}).catch(()=>{})
  process.exitCode=1
}finally{
  if(page)await page.evaluate(()=>({frames:window.hoverFixture?.frames,unknownSockets:window.hoverFixture?.unknownSockets,current:window.hoverFixture?.state.selected,hover:[...document.querySelectorAll('.monaco-resizable-hover')].map(el=>({visible:!!el.offsetHeight,text:el.textContent,html:el.outerHTML.slice(0,3000)}))})).then(value=>fs.writeFileSync(path.join(output,'browser-state.json'),JSON.stringify(value,null,2))).catch(()=>{})
  await browser.close()
  fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(report,null,2))
  console.log(JSON.stringify({passed:report.passed,checks:report.checks.length,supportedSyntaxLanguages:report.supportedSyntaxLanguages,error:report.failure?.message,errorCount:report.errors.length,unexpectedCount:report.unexpected.length,report:path.join(output,'report.json')},null,2))
}
