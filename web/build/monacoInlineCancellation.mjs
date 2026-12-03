// Monaco Editor 0.56.0 is Copyright (c) Microsoft Corporation, MIT licensed.
// Its upstream source and LICENSE remain intact. This build-only modification
// handles cancellation of one accessibility announcement at its own boundary.
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { dirname } from 'node:path'

export const MONACO_INLINE_CONTROLLER_SHA256 = '72fc96718a87c578df196c2937aad90e2c0fb16798ea0bed0ff9193b8b6f24fc'
const target = /(?:^|\/)monaco-editor\/esm\/vs\/editor\/contrib\/inlineCompletions\/browser\/controller\/inlineCompletionsController\.js$/i
const isTarget = id => target.test(String(id || '').split('?')[0].replace(/\\/g, '/'))
const asyncImport = "import { timeout } from '../../../../../base/common/async.js';"
const marker = '/** @description InlineCompletionsController.playAccessibilitySignalAndReadSuggestion */'
const firstWait = '            await timeout(50, cancelOnDispose(store));'
const secondWait = '            await waitForState(this._suggestWidgetAdapter.selectedItem, isUndefined, () => false, cancelOnDispose(store));'
const nextBlock = '        }));\n        // TODO@hediet'

export function patchMonacoInlineCancellation(source, id = 'Monaco inlineCompletionsController.js') {
  const code = source.replace(/\r\n/g, '\n')
  const digest = createHash('sha256').update(code).digest('hex')
  if (digest !== MONACO_INLINE_CONTROLLER_SHA256) {
    throw new Error(`Monaco 0.56.0 inline accessibility source fingerprint changed: ${id}. Review the narrow cancellation fix before updating Monaco.`)
  }
  const start = code.indexOf(marker)
  const end = code.indexOf(nextBlock, start)
  if (start < 0 || end < 0 || code.indexOf(marker, start + 1) !== -1) throw new Error('Monaco accessibility callback is not unique')
  const original = code.slice(start, end)
  if (!original.includes(firstWait) || !original.includes(secondWait)) throw new Error('Monaco accessibility wait structure changed')
  const safe = original.replace(firstWait,
    '            let announcementDisposed = false;\n'
    + '            store.add(toDisposable(() => { announcementDisposed = true; }));\n'
    + '            const announcementCancellation = cancelOnDispose(store);\n'
    + '            try {\n'
    + '            await timeout(50, announcementCancellation);')
    .replace(secondWait,
      '            await waitForState(this._suggestWidgetAdapter.selectedItem, isUndefined, () => false, announcementCancellation);')
    + '            } catch (error) {\n'
    + '                // store.clear() cancels this announcement without disposing the reusable store.\n'
    + '                if (announcementDisposed && announcementCancellation.isCancellationRequested && isCancellationError(error)) return;\n'
    + '                throw error;\n'
    + '            }\n'
  const patched = code.slice(0, start) + safe + code.slice(end)
  return '/*! Monaco Editor 0.56.0 | Copyright (c) Microsoft Corporation | MIT License; see monaco-editor/LICENSE. */\n'
    + patched.replace(asyncImport, asyncImport + "\nimport { isCancellationError } from '../../../../../base/common/errors.js';")
}

export function monacoInlineCancellationVitePlugin() {
  return {
    name: 'code-agent-monaco-inline-announcement-cancellation', enforce: 'pre',
    transform(code, id) {
      if (!isTarget(id)) return null
      return { code: patchMonacoInlineCancellation(code, id), map: null }
    },
  }
}

export function monacoInlineCancellationEsbuildPlugin() {
  return {
    name: 'code-agent-monaco-inline-announcement-cancellation',
    setup(build) {
      build.onLoad({ filter: /inlineCompletionsController\.js$/ }, async args => {
        if (!isTarget(args.path)) return undefined
        const code = await readFile(args.path, 'utf8')
        return { contents: patchMonacoInlineCancellation(code, args.path), loader: 'js', resolveDir: dirname(args.path) }
      })
    },
  }
}
