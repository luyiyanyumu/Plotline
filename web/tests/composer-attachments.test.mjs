import assert from 'node:assert/strict'
import test from 'node:test'
import { effectScope, ref } from 'vue'
import { api } from '../src/api.js'
import { useComposerAttachments } from '../src/composables/useComposerAttachments.js'

test('an upload interrupted by a draft switch keeps its own files and never resumes sending', async t => {
  const originalReader = globalThis.FileReader
  globalThis.FileReader = class {
    async readAsDataURL(file) {
      const content = Buffer.from(await file.arrayBuffer()).toString('base64')
      this.result = `data:application/octet-stream;base64,${content}`
      this.onload()
    }
  }
  const scope = effectScope()
  t.after(() => {
    scope.stop()
    if (originalReader === undefined) delete globalThis.FileReader
    else globalThis.FileReader = originalReader
  })

  const started = Promise.withResolvers()
  const firstUpload = Promise.withResolvers()
  const calls = []
  t.mock.method(api, 'uploadSessionFile', async (sessionId, name, content) => {
    calls.push({ sessionId, name, content })
    if (calls.length === 1) {
      started.resolve()
      return firstUpload.promise
    }
    return { name, path: `uploads/${name}`, size: 1 }
  })

  const key = ref('project:first')
  const attachments = scope.run(() => useComposerAttachments(() => key.value))
  attachments.add([new File(['a'], 'a.txt'), new File(['b'], 'b.txt')])
  const interrupted = attachments.upload('first')
  await started.promise
  assert.equal(attachments.uploading.value, true)

  key.value = 'project:second'
  assert.deepEqual(attachments.pending.value, [])
  assert.equal(attachments.uploading.value, false)
  attachments.add([new File(['c'], 'c.txt')])
  key.value = 'project:first'
  firstUpload.resolve({ name: 'a.txt', path: 'uploads/a.txt', size: 1 })
  assert.equal(await interrupted, null)
  assert.equal(calls.length, 1)

  const retried = await attachments.upload('first')
  assert.deepEqual(retried.files.map(file => file.path), ['uploads/a.txt', 'uploads/b.txt'])
  assert.deepEqual(calls, [
    { sessionId: 'first', name: 'a.txt', content: 'YQ==' },
    { sessionId: 'first', name: 'b.txt', content: 'Yg==' },
  ])
  key.value = 'project:second'
  attachments.complete(retried)
  assert.deepEqual(attachments.pending.value.map(item => item.file.name), ['c.txt'])
  key.value = 'project:first'
  assert.deepEqual(attachments.pending.value, [])
})
