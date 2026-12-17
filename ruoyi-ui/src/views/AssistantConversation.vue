<template>
  <main class="chat-page" aria-label="审批助手">
    <aside class="history" :class="{ collapsed: !historyOpen }" aria-label="历史对话">
      <div class="history-head">
        <h2 v-show="historyOpen">历史对话</h2>
        <button type="button" class="toggle" :aria-expanded="historyOpen" aria-controls="history-list"
          :aria-label="historyOpen ? '收起历史对话' : '历史对话'" :title="historyOpen ? '收起历史对话' : '展开历史对话'"
          @click="historyOpen = !historyOpen">
          <el-icon><Fold v-if="historyOpen" /><Expand v-else /></el-icon>
        </button>
      </div>
      <button class="new-chat" aria-label="新建会话" title="新建会话" :disabled="!canCompose || sending" @click="select('')">
        <el-icon><Plus /></el-icon><span v-show="historyOpen">新建会话</span>
      </button>
      <div v-show="historyOpen" id="history-list" class="history-list">
        <p v-if="!sessions.length && !issue" class="muted">{{ loading ? '正在读取…' : '发送消息后，会话会出现在这里' }}</p>
        <section v-for="group in historyGroups" :key="group.label" class="history-group">
          <h3>{{ group.label }}</h3>
          <div v-for="item in group.items" :key="item.sessionId" class="history-row">
            <button class="history-item" :title="item.title" :disabled="sending"
              :aria-current="item.sessionId === selected ? 'true' : undefined" @click="select(item.sessionId)">
              {{ item.title }}
            </button>
            <el-dropdown trigger="click" placement="bottom-end" :persistent="false" @command="manageSession(item, $event)">
              <button class="more" type="button" aria-label="更多操作" title="更多操作" :disabled="sending">
                <el-icon><MoreFilled /></el-icon>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="rename" :icon="EditPen">重命名会话</el-dropdown-item>
                  <el-dropdown-item command="delete" :icon="Delete" class="delete-session">删除会话</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </section>
      </div>
    </aside>

    <section class="chat-panel">
      <header class="chat-head">
        <h1>审批助手</h1>
        <span v-if="currentTitle">{{ currentTitle }}</span>
      </header>

      <div class="chat-body" :class="{ starting: !events.length }">
        <div ref="transcript" class="transcript">
          <ol v-if="events.length" class="conversation" aria-label="当前会话消息" aria-live="polite">
            <li v-for="event in events" :key="event.eventId">
              <div v-if="event.content" class="employee-message" role="group" aria-label="我">
                <p>{{ event.content }}</p>
              </div>
              <div class="assistant-message">
                <div class="author"><el-icon><Position /></el-icon>审批助手</div>
                <div class="reply-body">
                  <AssistantMarkdown v-if="event.reply" :text="event.reply" />
                  <p v-else-if="event.closed" class="muted">本轮已结束，当前没有可显示的答复。</p>
                  <p v-else class="waiting" role="status"><el-icon class="is-loading"><Loading /></el-icon>正在处理…</p>
                  <ReviewCard v-for="card in event.cards" :key="card.content.reviewId" :session="selected" :card="card" />
                </div>
              </div>
            </li>
          </ol>
          <p v-else-if="loading || reading" class="waiting" role="status">
            <el-icon class="is-loading"><Loading /></el-icon>正在读取会话…
          </p>
          <div v-else-if="canCompose && modelUseAllowed" class="welcome">
            <svg viewBox="0 0 112 80" width="112" height="80" aria-hidden="true">
              <path d="M8 62c14 9 31 3 30-5s-15-3-6 10q6 9 24 0" fill="none" stroke="currentColor"
                stroke-width="1.6" stroke-dasharray="3 5" stroke-linecap="round" opacity=".5" />
              <path d="M20 32 92 8 69 63 48 46 38 42Z" fill="currentColor" />
              <path d="m20 32 72-24-54 34Z" fill="var(--app-surface)" opacity=".45" />
              <path d="M38 42 92 8 48 46 42 61Z" fill="currentColor" />
              <path d="M38 42 92 8 48 46 42 61Z" fill="var(--app-text)" opacity=".26" />
              <path d="m42 61 6-15 9 7Z" fill="currentColor" opacity=".6" />
              <path d="M27 6q1 8 9 9-8 1-9 9-1-8-9-9 8-1 9-9" fill="#dea451" />
              <path d="M95 41q1 6 7 7-6 1-7 7-1-6-7-7 6-1 7-7" fill="currentColor" opacity=".6" />
            </svg>
            <h2>今天想办理什么审批？</h2>
            <p>我可以帮你查找流程、填写申请，或继续办理已有草稿。</p>
          </div>
        </div>

        <footer>
          <p v-if="issue" class="notice" role="status">
            <el-icon><Warning /></el-icon>{{ issue }}
            <button type="button" @click="reload">重新加载</button>
          </p>
          <p v-else-if="!loading && modelUseReason" class="notice" role="status">
            <el-icon><InfoFilled /></el-icon>{{ modelUseReason }}
          </p>
          <p v-if="sendError" role="status" class="notice"><el-icon><Warning /></el-icon>{{ sendError }}</p>
          <form class="composer" @submit.prevent="send">
            <textarea ref="textarea" v-model="draft" aria-label="给审批助手的消息" placeholder="描述你想办理的事项…"
              :disabled="!canCompose || sending" maxlength="16384" rows="1" @keydown.enter="onEnter" />
            <div class="composer-actions">
              <span>Enter 发送 · Shift + Enter 换行</span>
              <button class="send" type="submit" aria-label="发送" title="发送"
                :disabled="!canCompose || !modelUseAllowed || sending || !draft.trim()">
                <el-icon v-if="sending" class="is-loading"><Loading /></el-icon>
                <el-icon v-else><Top /></el-icon>
              </button>
            </div>
          </form>
          <div v-if="!events.length && !reading && canCompose && modelUseAllowed" class="prompts">
            <button v-for="prompt in prompts" :key="prompt.label" type="button" :disabled="sending || !canFillPrompt"
              @click="fillPrompt(prompt.text)">
              <el-icon><component :is="prompt.icon" /></el-icon>
              <span>{{ prompt.label }}</span>
              <small>{{ prompt.text }}</small>
            </button>
          </div>
          <p v-if="canCompose && modelUseAllowed" class="hint">请核对完整审阅卡。只有本人点击“确认提交”才会正式发起审批。</p>
        </footer>
      </div>
    </section>
  </main>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Delete, Document, EditPen, Expand, Fold, InfoFilled, Loading, MoreFilled,
  Plus, Position, RefreshRight, Search, Top, Warning
} from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useMediaQuery, useTextareaAutosize } from '@vueuse/core'
import ReviewCard from './assistant/ReviewCard.vue'
import AssistantMarkdown from './assistant/AssistantMarkdown.vue'
import request from '@/utils/request'
import useUserStore from '@/store/modules/user'

const user = useUserStore()
const recoveryDraft = useRoute().query.checkDraft
const sessions = ref([]), selected = ref(null), events = ref([])
const assistantAvailable = ref(false), modelUseAllowed = ref(false), modelUseReason = ref('')
const loading = ref(true), reading = ref(false), sending = ref(false)
const issue = ref(''), sendError = ref(''), transcript = ref(null)
const { textarea, input: draft } = useTextareaAutosize()
const narrow = useMediaQuery('(max-width: 760px)')
const historyOpen = ref(!narrow.value)
watch(narrow, small => { historyOpen.value = !small })
const currentTitle = computed(() => sessions.value.find(s => s.sessionId === selected.value)?.title)
const canCompose = computed(() => assistantAvailable.value && !loading.value && !issue.value)
const base = '/assistant/sessions'
const storageKey = () => 'assistant-session-' + user.id
const options = { suppressErrorMessage: true }
let timer, epoch = 0, disposed = false

const prompts = [
  { icon: Search, label: '查找审批流程', text: '我可以发起哪些审批流程？' },
  { icon: EditPen, label: '填写申请', text: '我想填写一份申请，需要提供哪些信息？' },
  { icon: Document, label: '查询我的草稿', text: '帮我列出已保存的申请草稿。' },
  { icon: RefreshRight, label: '继续办理', text: '我想继续填写草稿，先帮我确认是哪一份。' }
]
const canFillPrompt = computed(() => !draft.value.trim() || prompts.some(p => p.text === draft.value))

function fillPrompt(text) {
  draft.value = text
  textarea.value.focus()
}

// 服务端按最后活动时间降序返回。用本地自然日划分，跨月、跨年沿用 Date 的日历运算。
const historyGroups = computed(() => {
  const now = new Date()
  const starts = [0, 1, 7, 30].map(days => new Date(now.getFullYear(), now.getMonth(), now.getDate() - days).getTime())
  const groups = ['今天', '昨天', '过去 7 天', '过去 30 天', '更早'].map(label => ({ label, items: [] }))
  for (const item of sessions.value) {
    const index = starts.findIndex(start => item.lastActivityAt >= start)
    groups.at(index).items.push(item) // 未命中时 -1 即最后一组「更早」
  }
  return groups.filter(group => group.items.length)
})

async function manageSession(item, command) {
  const path = base + '/' + item.sessionId
  try {
    if (command === 'rename') {
      const { value } = await ElMessageBox.prompt('会话标题', '重命名会话', {
        inputValue: item.title, confirmButtonText: '保存', cancelButtonText: '取消',
        inputValidator: text => (text?.trim() && text.trim().length <= 80) || '请输入 1 到 80 个字符'
      })
      if (disposed || value.trim() === item.title) return
      await request.put(path, { title: value.trim() }, options)
    } else {
      await ElMessageBox.confirm('删除后将无法再访问此会话，已保存的申请草稿会保留。', '删除会话', {
        confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning'
      })
      if (disposed) return
      await request.delete(path, options)
      sessionStorage.removeItem(storageKey() + '/' + item.sessionId)
      if (selected.value === item.sessionId) setSelection('')
    }
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.warning(error.code === 409 ? error.message : '未能确认操作结果，请刷新后查看。')
  }
  if (!disposed && !sending.value) reload()
}
function current(version) { return !disposed && version === epoch }
function setSelection(id) {
  selected.value = id
  events.value = []
  draft.value = sendError.value = ''
  sessionStorage.setItem(storageKey(), id)
}
async function refreshMessages(version) {
  const id = selected.value
  if (!id || !current(version)) return
  const rows = await request.get(base + '/' + id + '/messages', options)
  if (!current(version)) return
  const el = transcript.value
  const follow = !events.value.length || (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80)
  events.value = rows
  if (follow) {
    await nextTick()
    if (current(version) && el) el.scrollTop = el.scrollHeight
  }
}
async function reload() {
  const version = ++epoch
  clearTimeout(timer)
  try {
    const info = await request.get('/assistant/conversations', options)
    if (!current(version)) return
    assistantAvailable.value = info.assistantAvailable
    modelUseAllowed.value = info.modelUseAllowed
    modelUseReason.value = info.modelUseReason || ''
    sessions.value = info.sessions
    // 空字符串表示主动进入新对话，轮询和重新聚焦不能将它切回旧会话。
    if (selected.value === null && typeof recoveryDraft === 'string' && /^[a-f0-9-]{36}$/.test(recoveryDraft)) {
      setSelection('')
      draft.value = '请只核对这份草稿的提交结果，草稿 ID ' + recoveryDraft
    }
    const prior = selected.value ?? sessionStorage.getItem(storageKey()) ?? sessions.value[0]?.sessionId
    const id = sessions.value.some(s => s.sessionId === prior) ? prior : ''
    if (id !== selected.value) setSelection(id)
    await refreshMessages(version)
    if (current(version)) issue.value = ''
  } catch {
    if (current(version)) {
      assistantAvailable.value = false
      modelUseAllowed.value = false
      modelUseReason.value = ''
      sessions.value = []
      events.value = []
      issue.value = '暂时无法读取审批会话，请检查登录状态后重试。'
    }
  } finally {
    if (current(version)) {
      reading.value = loading.value = false
      timer = setTimeout(reload, events.value.some(e => !e.closed) ? 1500 : 15000)
    }
  }
}
function select(id) {
  if (narrow.value) historyOpen.value = false
  if (selected.value === id) return
  if (!id) sessionStorage.removeItem(storageKey() + '/')
  setSelection(id)
  reading.value = !!id
  reload()
}
function onEnter(event) {
  if (event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  send()
}
async function send() {
  if (!canCompose.value || sending.value || !draft.value.trim()) return
  if (!modelUseAllowed.value) {
    sendError.value = modelUseReason.value
    return
  }
  const content = draft.value
  sending.value = true
  clearTimeout(timer)
  ++epoch
  try {
    const id = selected.value
    const key = storageKey() + '/' + id
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content))
    const digest = Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('')
    const prior = JSON.parse(sessionStorage.getItem(key) || 'null')
    const inputId = prior?.digest === digest ? prior.inputId : crypto.randomUUID()
    sessionStorage.setItem(key, JSON.stringify({ digest, inputId }))
    const path = id ? base + '/' + id + '/messages' : base + '/messages'
    const accepted = await request.post(path, { inputId, content }, options)
    sessionStorage.removeItem(key)
    if (!id && !disposed) {
      setSelection(accepted.sessionId)
      reading.value = true
    }
    draft.value = sendError.value = ''
  } catch { sendError.value = '发送确认尚未收到。重发相同内容可核对本次消息。' }
  finally { sending.value = false; if (!disposed) reload() }
}
function onFocus() { if (!sending.value) reload() }
onMounted(() => { reload(); window.addEventListener('focus', onFocus) })
onBeforeUnmount(() => { disposed = true; clearTimeout(timer); window.removeEventListener('focus', onFocus) })
</script>

<style scoped>
.chat-page {
  display: flex;
  height: calc(100dvh - 50px);
  min-height: 330px;
  color: var(--app-text);
  font-size: 14px;
  background: var(--app-surface);
}
.hasTagsView .chat-page { height: calc(100dvh - 84px); }
.fixed-header + .app-main .chat-page { height: 100%; }
h1, h2, p { margin: 0; }
button {
  padding: 0;
  color: inherit;
  background: transparent;
  border: 0;
  cursor: pointer;
  transition: background var(--app-motion-fast), border-color var(--app-motion-fast);
}
button:disabled { cursor: default; opacity: .55; }
.history, .chat-panel, .chat-body { display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.chat-panel, .chat-body, .transcript { flex: 1; }
.history {
  flex: none;
  width: 248px;
  padding: 0 14px;
  margin: 0;
  color: inherit;
  font: inherit;
  background: var(--app-page-bg);
  border-right: 1px solid var(--app-border);
}
.history-head, .chat-head, .new-chat, .author, .notice, .waiting, .composer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.history-head, .chat-head { min-height: 56px; }
.history-head { justify-content: space-between; padding-left: 10px; }
.history-head h2 { font-size: 15px; font-weight: 600; }
.toggle, .send { display: grid; place-items: center; width: 36px; height: 36px; border-radius: 8px; }
.toggle { color: var(--app-text-secondary); font-size: 19px; }
.toggle:hover, .history-row:hover, .history-row:focus-within { background: var(--app-surface-hover); }
.new-chat, .send { color: white; background: var(--el-color-primary); }
.new-chat {
  justify-content: center;
  min-height: 40px;
  margin: 6px 0 18px;
  font-weight: 550;
  border-radius: 10px;
}
.new-chat .el-icon { font-size: 18px; }
.new-chat:enabled:hover, .send:enabled:hover { background: var(--el-color-primary-dark-2); }
.history.collapsed { width: 62px; padding: 0 11px; }
.collapsed .history-head { justify-content: center; padding: 0; }
.history-list, .transcript { overflow-y: auto; }
.history-list { margin: 0 -6px; padding: 4px 6px 16px; }
.history .muted { padding: 14px 8px; font-size: 13px; }
.history-group + .history-group { margin-top: 20px; }
.history-group h3 {
  margin: 0 10px 6px;
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 550;
  line-height: 20px;
}
.history-row {
  display: flex;
  align-items: center;
  margin-bottom: 2px;
  padding-right: 5px;
  border-radius: 9px;
}
.history-item {
  flex: 1;
  min-width: 0;
  padding: 10px 5px 10px 11px;
  line-height: 20px;
  text-align: left;
  border-radius: inherit;
}
.history-item, .chat-head span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.history-row:has([aria-current=true]) {
  background: var(--app-primary-soft);
  box-shadow: inset 3px 0 var(--el-color-primary);
  font-weight: 600;
}
.more {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  color: var(--app-text-secondary);
  font-size: 16px;
  border-radius: 7px;
}
.more:hover, .more[aria-expanded=true] { background: var(--app-surface); color: var(--app-text); }
@media (hover: hover) and (pointer: fine) {
  .history-row:not(:hover, :focus-within) .more:not([aria-expanded=true]) { opacity: 0; }
}
.el-dropdown-menu__item.delete-session { color: var(--app-danger); }
.chat-head { gap: 16px; padding: 0 26px; border-bottom: 1px solid var(--el-border-color-lighter); }
.chat-head h1 { flex: none; font-size: 17px; font-weight: 600; }
.chat-head span { padding-left: 16px; color: var(--app-text-secondary); border-left: 1px solid var(--app-border); }
.conversation, footer { width: calc(100% - 48px); margin: 0 auto; }
.conversation { max-width: 780px; padding: 30px 0; font-size: 16px; list-style: none; }
.conversation > li + li { margin-top: 32px; }
.employee-message { display: flex; justify-content: flex-end; margin-bottom: 22px; }
.employee-message p {
  max-width: 76%;
  padding: 11px 17px;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  background: var(--app-primary-soft);
  border-radius: 18px 18px 5px 18px;
}
.author { margin-bottom: 8px; font-size: 14px; font-weight: 600; }
.author .el-icon {
  width: 26px;
  height: 26px;
  color: white;
  font-size: 16px;
  background: var(--el-color-primary);
  border-radius: 9px;
}
.reply-body { padding-left: 34px; }
.muted, .waiting, .hint, .welcome p, .composer-actions { color: var(--app-text-secondary); }
.waiting, .muted { font-size: 14px; line-height: 1.75; }
.history .muted, .starting .waiting { justify-content: center; text-align: center; }
.starting { justify-content: safe center; overflow-y: auto; padding: 24px 0; }
.starting .transcript { flex: none; overflow: visible; }
.welcome { padding: 0 20px; text-align: center; }
.welcome svg { color: var(--el-color-primary); }
.welcome h2 { margin: 14px 0 10px; font-weight: 650; font-size: 30px; line-height: 1.4; }
.welcome p { font-size: 15px; line-height: 1.6; }
footer { max-width: 800px; padding: 12px 0 18px; }
.starting footer { max-width: 740px; padding: 28px 0 0; }
.composer {
  padding: 16px 14px 12px 19px;
  border: 1px solid var(--app-border-strong);
  border-radius: 20px;
  box-shadow: 0 4px 18px rgb(23 45 37 / 6%);
  transition: border-color var(--app-motion-fast), box-shadow var(--app-motion-fast);
}
.composer:focus-within {
  border-color: var(--el-color-primary);
  box-shadow: 0 0 0 3px var(--app-primary-soft);
}
.composer textarea {
  display: block;
  width: 100%;
  max-height: 180px;
  min-height: 26px;
  padding: 0;
  color: inherit;
  font-size: 16px;
  line-height: 26px;
  background: transparent;
  border: 0;
  resize: none;
}
.composer textarea:focus-visible { outline: none !important; }
.composer textarea::placeholder { color: var(--app-text-muted); }
.composer-actions { justify-content: space-between; margin-top: 8px; font-size: 12px; }
.starting .composer-actions { margin-top: 22px; }
.send { flex: none; border-radius: 50%; font-size: 21px; }
.send:disabled { opacity: .45; }
.hint { margin-top: 12px; font-size: 12px; text-align: center; }
.starting .hint { margin-top: 24px; }
.notice {
  margin-bottom: 12px;
  padding: 12px 14px;
  line-height: 1.6;
  background: var(--app-page-bg);
  border-radius: 10px;
}
.notice .el-icon { flex: none; font-size: 18px; color: var(--el-color-warning); }
.notice button { flex: none; margin-left: auto; color: var(--el-color-primary); }
.prompts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 20px;
}
.prompts button {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 12px;
  align-items: center;
  padding: 15px 16px;
  line-height: 1.5;
  text-align: left;
  border: 1px solid var(--app-border);
  border-radius: 14px;
}
.prompts button:enabled:hover { background: var(--app-page-bg); border-color: var(--app-border-strong); }
.prompts span { font-weight: 600; }
.prompts small { color: var(--app-text-secondary); font-size: 13px; }
.prompts .el-icon {
  grid-row: span 2;
  width: 36px;
  height: 36px;
  color: var(--el-color-primary);
  font-size: 19px;
  background: color-mix(in srgb, currentColor 10%, var(--app-surface));
  border-radius: 11px;
}
.prompts button:nth-child(2) .el-icon { color: #b47a2d; }
.prompts button:nth-child(3) .el-icon { color: #5274b4; }
.prompts button:nth-child(4) .el-icon { color: var(--app-accent); }
@media (max-width: 760px) {
  .history:not(.collapsed) { width: 100%; }
  .history:not(.collapsed) + .chat-panel { display: none; }
  .prompts { grid-template-columns: 1fr; }
  .conversation, footer { width: calc(100% - 28px); }
  .welcome h2 { font-size: 23px; }
}
</style>
