import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compileScript, compileStyle, parse } from '@vue/compiler-sfc'

const url = new URL('../src/components/code/ExecutionTraceWindow.vue', import.meta.url)
const source = readFileSync(url, 'utf8')
const { descriptor, errors } = parse(source)
assert.deepEqual(errors, [])

test('trace window is a compiled native dialog with isolated current-session content and close semantics', () => {
  assert.ok(compileScript(descriptor, { id: 'trace-window-test', inlineTemplate: true }).content)
  assert.deepEqual(compileStyle({ source: descriptor.styles[0].content, id: 'trace-window-test', scoped: true }).errors, [])
  assert.match(descriptor.template.content, /<Teleport to="body">/)
  assert.match(descriptor.template.content, /<dialog[^>]*:aria-labelledby="titleId"/)
  assert.match(descriptor.template.content, /@cancel\.prevent="closeTrace\(\)"/)
  assert.match(descriptor.template.content, /<ExecutionTrace :key="sessionId" :events="events"/)
  assert.match(descriptor.template.content, /关闭窗口不会停止任务/)
  assert.doesNotMatch(descriptor.scriptSetup.content, /window\.open|api\.|emit\('stop'|\.stop\(/)
})

test('collaboration and trace share a header slot while a team-less session still offers trace access', () => {
  const background = readFileSync(new URL('../src/components/code/BackgroundAgentTasks.vue', import.meta.url), 'utf8')
  const { descriptor } = parse(background)
  const all = node => [node, ...(node.children || []).flatMap(all)]
  const controls = all(descriptor.template.ast).find(node => node.tag === 'div' && node.props?.some(prop => prop.name === 'class' && prop.value?.content === 'background-visualization'))
  assert.ok(controls)
  const monitor = controls.children.findIndex(node => node.tag === 'AgentTeamMonitor')
  const slot = controls.children.findIndex(node => node.tag === 'slot' && node.props.some(prop => prop.name === 'name' && prop.value?.content === 'tools'))
  assert.ok(monitor >= 0 && slot === monitor + 1)
  assert.match(descriptor.template.content, /matchingTeam \|\| loading \|\| error \|\| \$slots.tools/)
})
