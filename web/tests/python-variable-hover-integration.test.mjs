import test from 'node:test'
import assert from 'node:assert/strict'
import { describeSymbolHover } from '../src/lib/symbolHoverDocumentation.js'
import { compactSymbolHover } from '../src/lib/compactSymbolHover.js'
import { buildFullSymbolDocumentation } from '../src/lib/fullSymbolDocumentation.js'

const receipt = { contents: { kind: 'markdown', value: '```python\n(constant) SCHEDULES: dict[str, Unknown]\n```' } }
const comment = '频率 -> (显示名, 备份 cron 时间, 同步 cron 时间)'
function fixture() {
  const lines = ['# ' + comment, 'SCHEDULES = {"off": ("关闭自动备份", None, None)}', '', 'selected = SCHEDULES["off"]']
  const model = { lines, version: 1, getLanguageId: () => 'python', getVersionId() { return this.version },
    getValue() { throw new Error('Do not scan the complete source') },
    getLineCount: () => lines.length, getLineContent: line => lines[line - 1], getLineLength: line => lines[line - 1].length,
    getWordAtPosition(position) { const startColumn = lines[position.lineNumber - 1].indexOf('SCHEDULES') + 1
      return { word: 'SCHEDULES', startColumn, endColumn: startColumn + 9 } },
    tokenization: { hasTokens: true, hasAccurateTokensForLine: () => true,
      getLineTokens(line) { return { getTextLength: () => lines[line - 1].length, findTokenIndexAtOffset: () => 0,
        getStandardTokenType: () => lines[line - 1].startsWith('#') ? 1 : 0,
        getLanguageId: () => 'python', getEndOffset: () => lines[line - 1].length } } },
  }
  return model
}

test('the real Pyright constant receipt produces a documented dictionary in both hover readers', () => {
  const model = fixture(), before = JSON.stringify(receipt)
  const document = describeSymbolHover({ model, position: { lineNumber: 2, column: 3 }, serverResult: receipt })
  assert.equal(document.symbol.category, '变量')
  assert.equal(document.symbol.type, 'dict[str, Unknown]')
  assert.equal(document.symbol.typeExplanation, '字典；键为字符串，值类型尚未确定。')
  assert.equal(document.symbol.purpose, comment)
  assert.match(document.symbol.purposeSource, /代码注释.*第 1 行/)
  assert.deepEqual(document.symbol.attributes, ['常量标记（语言服务）'])
  const compact = compactSymbolHover(document).contents.map(item => item.value).join('\n')
  assert.match(compact, /备份 cron 时间/)
  assert.match(compact, /值类型尚未确定/)
  const full = buildFullSymbolDocumentation(document)
  assert.equal(full.purpose, comment)
  assert.ok(full.metadata.some(item => item.label === '类型说明' && item.value.includes('尚未确定')))
  assert.ok(full.provenance.some(item => item.value.includes('代码注释')))
  assert.equal(JSON.stringify(receipt), before)
  assert.equal(model.version, 1)
})

test('draft edits invalidate attached prose and references cannot borrow same-named declaration comments', () => {
  const model = fixture()
  model.lines[0] = ''; model.version++
  const changed = describeSymbolHover({ model, position: { lineNumber: 2, column: 3 }, serverResult: receipt })
  assert.equal(changed.symbol.purpose, undefined)
  assert.equal(changed.symbol.purposeSource, undefined)
  assert.match(changed.symbol.typeExplanation, /字典/)
  model.lines[0] = '# ' + comment; model.version++
  const reference = describeSymbolHover({ model, position: { lineNumber: 4, column: 14 }, serverResult: receipt })
  assert.equal(reference.symbol.purpose, undefined)
  assert.match(reference.symbol.typeExplanation, /字典/)
})
