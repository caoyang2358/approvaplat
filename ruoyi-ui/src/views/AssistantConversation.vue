<template>
  <main class="chat-page" aria-label="审批助手">
    <aside class="history" :class="{ expanded: historyOpen }" aria-label="历史对话">
      <div class="history-head">
        <h2>历史对话</h2>
        <button type="button" class="mobile-only" @click="historyOpen = false">收起</button>
      </div>
      <button class="new-chat" :disabled="!canCompose || sending" @click="create">
        <el-icon><Plus /></el-icon> 新建会话
      </button>
      <div class="history-list">
        <p v-if="!sessions.length" class="muted">{{ loading ? '正在读取…' : '暂无历史对话' }}</p>
        <button v-for="item in sessions" :key="item.sessionId" class="history-item"
          :aria-current="item.sessionId === selected ? 'true' : undefined" :disabled="sending"
          @click="select(item.sessionId)">
          <span>{{ title(item) }}</span><small>{{ formatTime(item.createdAt) }}</small>
        </button>
      </div>
    </aside>

    <section class="chat-panel">
      <header class="chat-head">
        <button class="mobile-only" type="button" @click="historyOpen = !historyOpen">历史对话</button>
        <h1>审批助手</h1>
      </header>
      <div ref="transcript" class="transcript">
        <div v-if="!events.length" class="empty">
          <el-icon class="chat-symbol"><ChatDotRound /></el-icon>
          <h2>{{ loading || reading ? '正在读取会话…' : selected ? '当前会话' : '开始对话' }}</h2>
          <p v-if="canCompose && modelUseAllowed && !reading">你可以问我能做什么，也可以查询你能发起的审批流程。</p>
        </div>
        <ol v-else class="conversation" aria-label="当前会话消息" aria-live="polite">
          <li v-for="event in events" :key="event.eventId">
            <div v-if="event.content" class="employee-message">
              <span class="author">我</span>
              <p>{{ event.content }}</p>
            </div>
            <div class="assistant-message">
              <span class="author">审批助手</span>
              <p>{{ event.reply || (event.closed ? '本轮已结束，当前没有可显示的答复。' : '正在处理…') }}</p>
            </div>
          </li>
        </ol>
      </div>

      <footer>
        <p v-if="issue" class="notice" role="status">{{ issue }}
          <button type="button" @click="reload">重新加载</button>
          <a v-if="localPlatform" href="http://127.0.0.1:11024/assistant">前往本机助手工作台</a>
        </p>
        <p v-else-if="!loading && modelUseReason" class="notice" role="status">{{ modelUseReason }}</p>
        <p v-if="sendError" role="status" class="notice">{{ sendError }}</p>
        <form class="composer" @submit.prevent="send">
          <textarea v-model="draft" aria-label="给审批助手的消息" placeholder="给审批助手发消息"
            :disabled="!canCompose || sending" maxlength="16384" rows="2" @keydown.enter="onEnter" />
          <button class="send" type="submit" :disabled="!canCompose || !modelUseAllowed || sending || !draft.trim()">发送</button>
        </form>
      </footer>
    </section>
  </main>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ChatDotRound, Plus } from '@element-plus/icons-vue'
import request from '@/utils/request'
import useUserStore from '@/store/modules/user'

const user = useUserStore()
const sessions = ref([]), selected = ref(''), events = ref([])
const assistantAvailable = ref(false), modelUseAllowed = ref(false), modelUseReason = ref('')
const loading = ref(true), reading = ref(false), sending = ref(false)
const issue = ref(''), sendError = ref(''), draft = ref(''), historyOpen = ref(false), transcript = ref(null)
const canCompose = computed(() => assistantAvailable.value && !loading.value && !issue.value)
const base = '/assistant/sessions'
const storageKey = () => 'assistant-session-' + user.id
const localPlatform = window.location.hostname === '127.0.0.1' && window.location.port === '1024'
const options = { suppressErrorMessage: true }
let timer, epoch = 0, disposed = false

function title(item) {
  return item.title || (assistantAvailable.value ? '新对话' : '会话记录')
}
function formatTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function current(version) { return !disposed && version === epoch }
function setSelection(id) {
  selected.value = id
  events.value = []
  draft.value = sendError.value = ''
  if (id) sessionStorage.setItem(storageKey(), id)
}
async function refreshMessages(version) {
  const id = selected.value
  if (!id || !current(version)) return
  const rows = await request.get(base + '/' + id + '/messages', options)
  if (!current(version)) return
  const el = transcript.value
  const follow = !events.value.length || (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80)
  events.value = rows
  const item = sessions.value.find(s => s.sessionId === id)
  if (item && rows[0]?.content) item.title = rows[0].content.slice(0, 48)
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
    const prior = selected.value || sessionStorage.getItem(storageKey())
    const id = sessions.value.find(s => s.sessionId === prior)?.sessionId || sessions.value[0]?.sessionId || ''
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
      issue.value = localPlatform ? '此平台入口未能加载审批会话。' : '暂时无法读取审批会话，请检查登录状态后重试。'
    }
  } finally {
    if (current(version)) {
      reading.value = loading.value = false
      timer = setTimeout(reload, events.value.some(e => !e.closed) ? 1500 : 15000)
    }
  }
}
function select(id) {
  historyOpen.value = false
  if (selected.value === id) return
  setSelection(id)
  reading.value = true
  reload()
}
async function createSession() {
  const { sessionId } = await request.post(base)
  if (disposed) return
  sessions.value.unshift({ sessionId, createdAt: new Date(), title: null })
  setSelection(sessionId)
  historyOpen.value = false
  return sessionId
}
async function create() {
  if (!canCompose.value || sending.value) return
  sending.value = true
  clearTimeout(timer)
  ++epoch
  try { await createSession() }
  catch { sendError.value = '新建会话失败，请重试。' }
  finally { sending.value = false; if (!disposed) reload() }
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
    const id = selected.value || await createSession()
    if (!id || disposed) return
    draft.value = content
    const key = storageKey() + '/' + id
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content))
    const digest = Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('')
    const prior = JSON.parse(sessionStorage.getItem(key) || 'null')
    const inputId = prior?.digest === digest ? prior.inputId : crypto.randomUUID()
    sessionStorage.setItem(key, JSON.stringify({ digest, inputId }))
    await request.post(base + '/' + id + '/messages', { inputId, content })
    sessionStorage.removeItem(key)
    draft.value = sendError.value = ''
  } catch { sendError.value = '发送确认尚未收到。重发相同内容可核对本次消息。' }
  finally { sending.value = false; if (!disposed) reload() }
}
function onFocus() { if (!sending.value) reload() }
onMounted(() => { reload(); window.addEventListener('focus', onFocus) })
onBeforeUnmount(() => { disposed = true; clearTimeout(timer); window.removeEventListener('focus', onFocus) })
</script>

<style scoped>
.chat-page { display: grid; grid-template-columns: minmax(185px, 24%) minmax(0, 1fr); height: calc(100dvh - 90px); min-height: 330px; color: var(--el-text-color-primary); background: var(--el-bg-color); }
.history, .chat-panel, .empty { display: flex; flex-direction: column; min-height: 0; }
.history { padding: 20px 14px; background: var(--el-fill-color-lighter); border-right: 1px solid var(--el-border-color-light); }
.history-head, .chat-head { display: flex; align-items: center; gap: 12px; }
.history h2 { margin: 0; font-size: 15px; }
button { cursor: pointer; font: inherit; }
button:disabled { cursor: default; opacity: .55; }
.new-chat { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 10px; margin: 16px 0; color: var(--el-text-color-primary); border: 1px solid var(--el-border-color); border-radius: 9px; background: var(--el-bg-color); }
.history-list, .transcript { overflow-y: auto; }
.history-item { display: grid; gap: 6px; width: 100%; text-align: left; color: inherit; background: transparent; border: 0; border-radius: 8px; padding: 10px; margin-bottom: 3px; }
.history-item span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.history-item small, .muted, .author, .empty p { color: var(--el-text-color-secondary); }
.history-item:hover, .history-item[aria-current=true] { background: var(--el-color-primary-light-9); }
.chat-head { min-height: 56px; padding: 0 24px; border-bottom: 1px solid var(--el-border-color-lighter); }
.chat-head h1 { font-size: 18px; margin: 0; }
.transcript { flex: 1; }
.empty { justify-content: center; align-items: center; height: 100%; text-align: center; padding: 24px; }
.chat-symbol { font-size: 32px; color: var(--el-color-primary); }
.empty h2 { font-size: 21px; margin: 12px 0 4px; }
.conversation, footer { width: min(100%, 820px); margin: auto; padding: 20px clamp(16px, 4vw, 48px); box-sizing: border-box; }
.conversation { list-style: none; }
.conversation li > div { display: flex; flex-direction: column; align-items: flex-start; margin: 10px 0 20px; }
.conversation li .employee-message { align-items: flex-end; }
.author { font-size: 12px; }
.conversation p { margin: 5px 0 0; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.employee-message p { background: var(--el-color-primary-light-9); border-radius: 14px 14px 3px 14px; padding: 9px 14px; max-width: 90%; }
footer { margin: 0 auto; padding-top: 6px; }
.composer { display: flex; align-items: flex-end; gap: 10px; padding: 12px; border: 1px solid var(--el-border-color); border-radius: 14px; }
.composer:focus-within { border-color: var(--el-color-primary); }
textarea { flex: 1; min-width: 0; resize: none; color: inherit; background: transparent; font: inherit; line-height: 1.5; border: 0; outline: 0; }
.send { border: 0; border-radius: 8px; padding: 8px 14px; color: white; background: var(--el-color-primary); }
.notice { font-size: 14px; line-height: 1.5; }
.notice a, .notice button, .mobile-only { color: var(--el-color-primary); border: 0; background: transparent; }
.mobile-only { display: none; }
@media (max-width: 760px) {
  .chat-page { grid-template-columns: 1fr; position: relative; height: calc(100dvh - 148px); }
  .history { display: none; }
  .history.expanded { display: flex; position: absolute; z-index: 2; inset: 0 auto 0 0; width: min(86%, 300px); background: var(--el-bg-color); box-shadow: var(--el-box-shadow-light); }
  .history-head { justify-content: space-between; }
  .mobile-only { display: inline-block; }
}
</style>
