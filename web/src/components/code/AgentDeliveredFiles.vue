<script setup>
import { onBeforeUnmount, reactive } from 'vue'
import { api } from '../../api.js'
import UiIcon from '../ui/UiIcon.vue'

const props = defineProps({
  sessionId: { type: String, required: true },
  files: { type: Array, required: true },
})

const downloads = reactive(new Map())
let active = true
onBeforeUnmount(() => { active = false })

function fileName(file) {
  return (typeof file.display_name === 'string' && file.display_name.trim()) || file.filename
}

function fileSize(size) {
  if (!Number.isSafeInteger(size) || size < 0) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 ** 2) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 ** 2).toFixed(1)} MB`
}

async function download(file) {
  if (downloads.get(file.filename) === 'pending') return
  downloads.set(file.filename, 'pending')
  let url, anchor
  try {
    url = await api.artifactBlobUrl(props.sessionId, file.filename)
    if (!active) return
    anchor = document.createElement('a')
    anchor.href = url
    anchor.download = fileName(file)
    anchor.hidden = true
    document.body.appendChild(anchor)
    anchor.click()
    downloads.delete(file.filename)
  } catch {
    if (active) downloads.set(file.filename, 'failed')
  } finally {
    anchor?.remove()
    if (url) setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}
</script>

<template>
  <ul class="agent-delivered-files" aria-label="交付文件">
    <li v-for="file in files" :key="file.filename" class="agent-delivered-file">
      <span class="file-icon"><UiIcon name="file" :size="18" /></span>
      <div class="file-info">
        <strong class="file-name" dir="auto">{{ fileName(file) }}</strong>
        <small v-if="fileSize(file.size) || file.description" class="file-details">
          <span v-if="fileSize(file.size)" class="file-size">{{ fileSize(file.size) }}</span>
          <span v-if="file.description" class="file-description" dir="auto">{{ file.description }}</span>
        </small>
      </div>
      <button
        type="button"
        class="file-download"
        :aria-disabled="downloads.get(file.filename) === 'pending' || undefined"
        :aria-label="`${downloads.get(file.filename) === 'failed' ? '重试下载' : '下载'} ${fileName(file)}`"
        @click="download(file)"
      >
        <UiIcon name="download" :size="15" />
        <span>{{ downloads.get(file.filename) === 'pending' ? '下载中…' : downloads.get(file.filename) === 'failed' ? '重试' : '下载' }}</span>
      </button>
      <p v-if="downloads.get(file.filename) === 'failed'" class="file-error" role="alert">无法下载此文件，请重试。</p>
    </li>
  </ul>
</template>

<style scoped>
.agent-delivered-files { display: grid; gap: 6px; margin: 0; padding: 0; min-width: 0; list-style: none; }
.agent-delivered-file { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center; column-gap: 9px; min-width: 0; padding: 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--panel-soft); }
.file-icon { display: grid; place-items: center; width: 32px; height: 32px; border-radius: 5px; color: var(--accent); background: var(--accent-soft); }
.file-info { min-width: 0; }
.file-name { display: block; color: var(--text); font-size: var(--fs-xs); font-weight: var(--fw-semibold); overflow-wrap: anywhere; }
.file-details { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; margin-top: 2px; color: var(--muted); font-size: var(--fs-2xs); overflow-wrap: anywhere; }
.file-size { white-space: nowrap; font-variant-numeric: tabular-nums; }
.file-download { display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 32px; padding: 4px 8px; border: 1px solid var(--border); border-radius: 5px; color: var(--accent); background: var(--panel); font-size: var(--fs-xs); white-space: nowrap; cursor: pointer; }
.file-download:hover:not([aria-disabled='true']) { background: var(--hover); }
.file-download:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.file-download[aria-disabled='true'] { color: var(--muted); cursor: wait; }
.file-error { grid-column: 2 / -1; margin: 5px 0 0; color: var(--err); font-size: var(--fs-2xs); }
</style>
