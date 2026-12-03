import { Marked } from 'marked'

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[character])
}

function safeHref(value) {
  const href = String(value || '').trim()
  if (/[\u0000-\u0020\u007f]/.test(href)) return ''
  if (!/^(?:https?:\/\/|mailto:)/i.test(href)) return ''
  try {
    const url = new URL(href)
    return ['http:', 'https:', 'mailto:'].includes(url.protocol) ? href : ''
  } catch { return '' }
}

function linkHtml(href, title, label) {
  const safe = safeHref(href)
  if (!safe) return label
  const tooltip = title ? ` title="${escapeHtml(title)}"` : ''
  return `<a href="${escapeHtml(safe)}"${tooltip} target="_blank" rel="noopener noreferrer">${label}</a>`
}

// A private renderer avoids changing ChatView's marked instance. Model output
// may contain arbitrary HTML: only Markdown-generated elements enter the DOM.
// Images stay as links, so replaying a response cannot load remote resources.
const safeRenderer = {
  html({ text }) { return escapeHtml(text) },
  link({ href, title, tokens }) {
    return linkHtml(href, title, this.parser.parseInline(tokens))
  },
  image({ href, title, text }) {
    return linkHtml(href, title, escapeHtml(text || '查看图片'))
  },
}

const markdown = new Marked({ gfm: true, breaks: true, async: false, renderer: safeRenderer })

export function renderMarkdown(value) {
  return markdown.parse(String(value ?? ''))
}

// Resolve a link against the document's directory; a path passed to the file
// opener must always be relative to this project, including after URL decoding.
function documentTarget(href, sourcePath) {
  const hash = href.indexOf('#')
  let path, anchor
  try {
    path = decodeURIComponent(hash < 0 ? href : href.slice(0, hash))
    anchor = hash < 0 ? '' : decodeURIComponent(href.slice(hash + 1))
  } catch { return null }
  if (/[\\:?\u0000-\u001f\u007f]/.test(path) || path.startsWith('/')) return null
  if (!path) return hash < 0 ? null : { path: sourcePath, anchor }
  if (!/\.(?:md|markdown|mdown|mkd)$/i.test(path)) return null
  const parts = sourcePath.replaceAll('\\', '/').split('/').slice(0, -1)
  for (const part of path.split('/')) {
    if (part === '..') {
      if (!parts.length) return null
      parts.pop()
    } else if (part && part !== '.') parts.push(part)
  }
  return { path: parts.join('/'), anchor }
}

export function renderMarkdownDocument(value, sourcePath = '') {
  const headingIds = new Set()
  const nextSuffix = new Map()
  const document = new Marked({
    gfm: true, breaks: false, async: false,
    renderer: {
      ...safeRenderer,
      link({ href, title, tokens }) {
        const label = this.parser.parseInline(tokens)
        const target = documentTarget(href, sourcePath)
        if (!target) return linkHtml(href, title, label)
        const tooltip = title ? ` title="${escapeHtml(title)}"` : ''
        return `<a href="#${escapeHtml(encodeURIComponent(target.anchor))}" data-document-path="${escapeHtml(target.path)}" data-document-anchor="${escapeHtml(target.anchor)}"${tooltip}>${label}</a>`
      },
      heading({ depth, tokens }) {
        const text = this.parser.parseInline(tokens, this.parser.textRenderer)
        const stem = text.trim().toLowerCase().replace(/[^\p{L}\p{N}\p{M}\s_-]/gu, '').replace(/\s/g, '-') || 'section'
        let id = stem
        let suffix = nextSuffix.get(stem) || 0
        while (headingIds.has(id)) id = `${stem}-${++suffix}`
        nextSuffix.set(stem, suffix)
        headingIds.add(id)
        return `<h${depth} data-heading="${escapeHtml(id)}">${this.parser.parseInline(tokens)}</h${depth}>\n`
      },
    },
  })
  return document.parse(String(value ?? ''))
}
