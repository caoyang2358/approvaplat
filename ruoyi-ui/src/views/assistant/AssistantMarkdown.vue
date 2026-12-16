<template>
  <div class="markdown" v-html="safeHtml" />
</template>

<script>
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'

const markdown = new MarkdownIt({ html: false, breaks: true }).disable('image')

export default {
  props: { text: { type: String, required: true } },
  computed: {
    safeHtml() {
      // 只展示排版和文本。模型回复不能加载外部资源或生成可操作的链接、表单。
      return DOMPurify.sanitize(markdown.render(this.text), {
        ALLOWED_TAGS: [
          'p', 'br', 'strong', 'em', 's', 'blockquote', 'hr', 'pre', 'code',
          'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li',
          'table', 'thead', 'tbody', 'tr', 'th', 'td'
        ],
        ALLOWED_ATTR: ['start']
      })
    }
  }
}
</script>

<style scoped>
.markdown { line-height: 1.8; overflow-wrap: anywhere; }
.markdown :deep(:is(p, ul, ol, pre, table, blockquote)) { margin: 12px 0; }
.markdown :deep(:is(h1, h2, h3, h4, h5, h6)) {
  margin: 22px 0 8px;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.5;
}
.markdown :deep(h1) { font-size: 21px; }
.markdown :deep(h2) { font-size: 18px; }
.markdown :deep(:is(ul, ol)) { padding-left: 1.5em; }
.markdown :deep(li + li) { margin-top: 4px; }
.markdown :deep(li::marker) { color: var(--el-color-primary); }
.markdown :deep(blockquote) {
  padding-left: 14px;
  color: var(--app-text-secondary);
  border-left: 3px solid var(--app-border-strong);
}
.markdown :deep(hr) { margin: 20px 0; border: 0; border-top: 1px solid var(--app-border); }
.markdown :deep(code) {
  padding: 2px 5px;
  font: 0.92em/1.65 Consolas, monospace;
  background: var(--app-surface-soft);
  border-radius: 4px;
}
.markdown :deep(pre) {
  padding: 14px 16px;
  overflow-x: auto;
  background: var(--app-page-bg);
  border: 1px solid var(--app-border);
  border-radius: 10px;
}
.markdown :deep(pre code) { padding: 0; background: none; }
.markdown :deep(table) {
  display: block;
  width: fit-content;
  max-width: 100%;
  overflow-x: auto;
  font-size: 14px;
  border: 1px solid var(--app-border);
  border-spacing: 0;
  border-radius: 10px;
}
.markdown :deep(:is(th, td)) { min-width: 7em; padding: 9px 16px; text-align: left; }
.markdown :deep(th) { background: var(--app-page-bg); font-weight: 600; }
.markdown :deep(td) { border-top: 1px solid var(--app-border); }
.markdown :deep(> :first-child) { margin-top: 0; }
.markdown :deep(> :last-child) { margin-bottom: 0; }
</style>
