import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { parse } from '@vue/compiler-sfc'

const { descriptor, errors } = parse(readFileSync(new URL('../src/components/code/AiPanel.vue', import.meta.url), 'utf8'))
assert.deepEqual(errors, [])
const all = node => [node, ...(node.children || []).flatMap(all)]
const nodes = all(descriptor.template.ast)
const classHas = (node, name) => node.props?.some(prop => prop.type === 6 && prop.name === 'class' && prop.value?.content.split(/\s+/).includes(name))

test('conversation tool declarations precede the executable name, parameters and state', () => {
  const tool = nodes.find(node => node.tag === 'div' && classHas(node, 'tool'))
  assert.ok(tool)
  const explanation = tool.children.findIndex(node => node.tag === 'ToolExplanation')
  const executable = tool.children.findIndex(node => node.tag === 'button' && classHas(node, 'tool-head'))
  assert.ok(explanation >= 0 && executable > explanation)
})

test('trace opens beside collaboration and does not replace the conversation or its actions', () => {
  const body = nodes.find(node => node.tag === 'div' && classHas(node, 'conversation-body'))
  assert.ok(body)
  const history = body.children.find(node => classHas(node, 'list'))
  assert.ok(!history.props.some(prop => prop.type === 7 && ['show', 'if'].includes(prop.name)))
  assert.ok(!body.children.some(node => node.tag === 'ExecutionTrace'))
  const background = nodes.find(node => node.tag === 'BackgroundAgentTasks')
  assert.ok(background)
  const tools = background.children.find(node => node.tag === 'template' && node.props?.some(prop => prop.type === 7 && prop.name === 'slot' && prop.arg?.content === 'tools'))
  assert.ok(tools?.children.some(node => node.tag === 'ExecutionTraceWindow'))
  assert.ok(!nodes.some(node => classHas(node, 'activity-views')))
  const approval = body.children.find(node => node.tag === 'ApprovalRequest')
  const questions = body.children.find(node => classHas(node, 'question-requests'))
  assert.ok(approval && questions)
  for (const action of [approval, questions]) {
    assert.ok(!action.props.some(prop => prop.type === 7 && /activityView/.test(prop.exp?.content || '')))
  }
})
