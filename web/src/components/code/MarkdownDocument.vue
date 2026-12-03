<script setup>
import { computed, ref, watch } from 'vue'
import { renderMarkdownDocument } from '../../lib/markdown.js'

const props = defineProps({
  text: { type: String, default: '' },
  path: { type: String, required: true },
  projectId: { type: String, default: '' },
  tree: { type: String, default: 'main' },
})
const emit = defineEmits(['open-file'])
const article = ref(null)
const html = computed(() => renderMarkdownDocument(props.text, props.path))
let pendingAnchor = null

function goToHeading(anchor) {
  const el = article.value
  if (!el) return
  if (!anchor) { el.scrollTop = 0; return }
  const heading = el.querySelector(`[data-heading="${CSS.escape(anchor.toLowerCase())}"]`)
  if (heading) el.scrollTop += heading.getBoundingClientRect().top - el.getBoundingClientRect().top - 16
}

function followLink(event) {
  const link = event.target.closest?.('a[data-document-path]')
  if (!link) return
  event.preventDefault()
  const { documentPath: path, documentAnchor: anchor } = link.dataset
  if (path === props.path) return goToHeading(anchor)
  pendingAnchor = { projectId: props.projectId, tree: props.tree, path, anchor }
  emit('open-file', { path })
}

watch([() => props.path, () => props.tree, () => props.projectId], () => {
  const target = pendingAnchor
  pendingAnchor = null
  goToHeading(target?.path === props.path && target.projectId === props.projectId && target.tree === props.tree ? target.anchor : '')
}, { flush: 'post' })
</script>

<template>
  <article ref="article" class="markdown-document" aria-label="Markdown 预览" tabindex="0" @click="followLink">
    <div class="document-body" v-html="html" />
  </article>
</template>

<style scoped>
.markdown-document {
  flex: 1; min-height: 0; min-width: 0; overflow: auto; overscroll-behavior: contain;
  background: var(--panel); color: var(--text); font-size: 15px; line-height: 1.8;
}
.markdown-document:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.document-body {
  box-sizing: border-box; max-width: 840px; margin: 0 auto; padding: 30px clamp(18px, 5%, 46px) 56px;
  overflow-wrap: anywhere;
}
.document-body :deep(> :first-child) { margin-top: 0; }
.document-body :deep(> :last-child) { margin-bottom: 0; }
.document-body :deep(:is(h1, h2, h3, h4, h5, h6)) { margin: 1.6em 0 .55em; font-weight: 650; line-height: 1.4; }
.document-body :deep(h1) { font-size: 1.9em; }
.document-body :deep(h2) { font-size: 1.5em; padding-bottom: .25em; border-bottom: 1px solid var(--border); }
.document-body :deep(h3) { font-size: 1.24em; }
.document-body :deep(h4) { font-size: 1.1em; }
.document-body :deep(:is(h5, h6)) { font-size: 1em; }
.document-body :deep(:is(p, ol, ul, blockquote, pre, table)) { margin: 0 0 1em; }
.document-body :deep(:is(ol, ul)) { padding-inline-start: 1.7em; }
.document-body :deep(li > :is(ol, ul)) { margin-bottom: 0; }
.document-body :deep(li + li) { margin-top: .25em; }
.document-body :deep(input[type="checkbox"]) { accent-color: var(--accent); }
.document-body :deep(hr) { margin: 1.8em 0; border: none; border-top: 1px solid var(--border); }
.document-body :deep(blockquote) { padding-inline-start: 1em; border-inline-start: 3px solid var(--accent-border); color: var(--text-2); }
.document-body :deep(blockquote > :last-child) { margin-bottom: 0; }
.document-body :deep(a) { color: var(--accent); text-decoration: underline; text-underline-offset: .16em; }
.document-body :deep(a:hover) { color: var(--accent-hover); }
.document-body :deep(a:focus-visible) { outline: 2px solid var(--accent); outline-offset: 2px; }
.document-body :deep(code) { padding: .12em .32em; border-radius: 4px; background: var(--panel-soft); font: .9em/1.55 var(--font-mono, Consolas, monospace); }
.document-body :deep(pre) { overflow-x: auto; padding: 14px 16px; border: 1px solid var(--border); border-radius: 6px; background: var(--panel-soft); }
.document-body :deep(pre code) { display: block; padding: 0; background: transparent; white-space: pre; overflow-wrap: normal; }
.document-body :deep(table) { display: block; width: max-content; max-width: 100%; overflow-x: auto; border-collapse: collapse; font-size: .94em; }
.document-body :deep(:is(th, td)) { padding: .45em .8em; border: 1px solid var(--border); vertical-align: top; }
.document-body :deep(th) { background: var(--panel-soft); font-weight: 600; }
.document-body :deep(th:not([align])) { text-align: start; }
</style>
