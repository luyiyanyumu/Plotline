import test from 'node:test'
import assert from 'node:assert/strict'
import { findLocalApiDocumentation } from '../src/lib/localApiDocumentation.js'
import { stdlibApiDocumentation } from '../src/lib/localApiDocumentationStdlib.js'
import { webApiDocumentation } from '../src/lib/localApiDocumentationWeb.js'
import { documentationHref } from '../src/lib/quickDocumentation.js'

test('every bundled entry is reachable and links to an HTTPS API reference', () => {
  const catalogs = { ...stdlibApiDocumentation, typescript: webApiDocumentation }
  for (const [language, entries] of Object.entries(catalogs)) {
    for (const { original, symbol, url, summary } of entries) {
      const name = symbol.split(/\.|::/).at(-1)
      const sections = [{ kind: 'plaintext', value: original }]
      assert.deepEqual(findLocalApiDocumentation({ language, name, sections }), { symbol, url, summary })
      assert.ok(documentationHref(url).startsWith('https:'), symbol)
      assert.match(summary, /\p{Script=Han}/u, symbol)
    }
  }
})

test('API matches require the language, hovered name and complete lead description', () => {
  const docs = { language: 'typescript', name: 'map' }
  const description = 'Calls a defined callback function on each element of an array, and returns an array that contains the results.'
  const lookup = (value, options) => findLocalApiDocumentation({ ...docs, ...options, sections: [{ kind: 'markdown', value }] })
  const signature = '```typescript\n(method) Array<T>.map<U>(callbackfn: (value: T) => U): U[]\n```\n\n'
  assert.equal(lookup(`${signature}---\n\n${description.replace('and returns', '\nand returns')}`).symbol, 'Array.prototype.map')
  assert.equal(lookup(description, { language: 'python' }), null)
  assert.equal(lookup(description, { name: 'remap' }), null)
  assert.equal(lookup(`${description} The input is mutated.`), null)
  assert.equal(lookup(`Looks up a named game board.\n\n${description}`), null)
  assert.equal(lookup(`> ${description}`), null)
  assert.equal(lookup(`\`\`\`text\n${description}\n\`\`\``), null)
})
