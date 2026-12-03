import { computed, onScopeDispose, shallowReactive, watch } from 'vue'
import { api, readFileBase64 } from '../api.js'

const MAX_FILES = 10
const MAX_FILE_BYTES = 30 * 1024 * 1024
const PREVIEW_TYPES = /^image\/(png|jpeg|gif|webp|bmp|avif)$/i

export function useComposerAttachments(getDraftKey) {
  const drafts = shallowReactive(new Map())
  const errors = shallowReactive(new Map())
  const uploads = shallowReactive(new Set())
  const pending = computed(() => drafts.get(getDraftKey()) || [])
  const error = computed(() => errors.get(getDraftKey()) || '')
  const uploading = computed(() => uploads.has(getDraftKey()))
  let nextId = 0, revision = 0, disposed = false

  watch(getDraftKey, () => { revision += 1 }, { flush: 'sync' })

  function discard(key, ids) {
    const kept = []
    for (const item of drafts.get(key) || []) {
      if (!ids.has(item.id)) kept.push(item)
      else if (item.preview) URL.revokeObjectURL(item.preview)
    }
    if (kept.length) drafts.set(key, kept)
    else drafts.delete(key)
  }

  function add(files) {
    const key = getDraftKey()
    if (!key || disposed) return
    if (uploads.has(key)) {
      errors.set(key, '正在上传附件，稍后可继续添加。')
      return
    }
    const items = [...pending.value]
    const notices = []
    for (const file of files) {
      if (items.length >= MAX_FILES) {
        notices.push(`每条消息最多添加 ${MAX_FILES} 个附件。`)
        break
      }
      if (!file.size) notices.push(`「${file.name}」是空文件，无法添加。`)
      else if (file.size > MAX_FILE_BYTES) notices.push(`「${file.name}」超过 30 MB 上限。`)
      else items.push({ id: ++nextId, file, preview: PREVIEW_TYPES.test(file.type) ? URL.createObjectURL(file) : '' })
    }
    if (items.length) drafts.set(key, items)
    if (notices.length) errors.set(key, notices.join(' '))
    else errors.delete(key)
  }

  function paste(event) {
    const data = event.clipboardData
    if (!data || !getDraftKey()) return
    const files = Array.from(data.files || [])
    if (!files.length) {
      for (const item of data.items || []) {
        const file = item.kind === 'file' ? item.getAsFile() : null
        if (file) files.push(file)
      }
    }
    if (!files.length) return
    // File and text can coexist in the same paste. Leave the textarea's native
    // selection replacement in charge of any text that came with the files.
    if (!data.getData('text/plain')) event.preventDefault()
    add(files)
  }

  function remove(id) {
    const key = getDraftKey()
    if (!key || uploads.has(key)) return
    discard(key, new Set([id]))
    errors.delete(key)
  }

  async function upload(sessionId) {
    const key = getDraftKey(), version = revision
    if (!key || !sessionId || disposed || uploads.has(key)) return null
    const items = pending.value
    if (!items.length) return { key, ids: [], files: [] }

    const current = () => !disposed && revision === version && getDraftKey() === key
    const files = []
    uploads.add(key)
    errors.delete(key)
    try {
      for (const item of items) {
        if (!item.uploaded) {
          try {
            const content = await readFileBase64(item.file)
            if (!current()) return null
            const result = await api.uploadSessionFile(sessionId, item.file.name, content)
            if (!result?.name || !result.path) throw new Error('服务器未返回有效的附件信息')
            // A completed upload belongs to its original draft, even if the
            // user switched sessions while the request was in flight.
            item.uploaded = { name: result.name, path: result.path, size: result.size }
          } catch (cause) {
            if (current()) errors.set(key, `「${item.file.name}」上传失败。${cause?.message || '请重试。'}`)
            return null
          }
        }
        if (!current()) return null
        files.push(item.uploaded)
      }
      return { key, ids: items.map(item => item.id), files }
    } finally {
      uploads.delete(key)
    }
  }

  function complete({ key, ids }) {
    if (!disposed && ids.length) discard(key, new Set(ids))
  }

  onScopeDispose(() => {
    disposed = true
    for (const items of drafts.values()) {
      for (const item of items) if (item.preview) URL.revokeObjectURL(item.preview)
    }
    drafts.clear()
    errors.clear()
    uploads.clear()
  })

  return { pending, error, uploading, add, paste, remove, upload, complete }
}
