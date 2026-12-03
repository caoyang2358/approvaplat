<template>
  <section class="conversation" aria-labelledby="assistant-title">
    <header>
      <h2 id="assistant-title">审批助手</h2>
      <el-button v-if="!opened" @click="open">打开会话</el-button>
      <template v-else>
        <el-select v-model="session" aria-label="选择审批会话" placeholder="选择会话" :disabled="sending">
          <el-option v-for="(id, i) in sessions" :key="id" :value="id" :label="'会话 ' + (sessions.length - i)" />
        </el-select>
        <el-button :disabled="sending" @click="create">新建会话</el-button>
      </template>
    </header>
    <template v-if="opened && session">
      <ol aria-live="polite">
        <li v-for="event in events" :key="event.eventId">
          <p v-if="event.content"><b>我</b> {{ event.content }}</p>
          <p><b>助手</b> {{ event.reply || (event.closed ? '本轮已结束，可查看内容受当前权限限制。' : '正在处理…') }}</p>
        </li>
      </ol>
      <form @submit.prevent="send">
        <el-input v-model="draft" type="textarea" aria-label="给审批助手的消息" maxlength="16384" :disabled="sending" />
        <el-button type="primary" native-type="submit" :disabled="sending || !draft.trim()">发送</el-button>
      </form>
    </template>
    <p v-if="notice" role="status">{{ notice }}</p>
  </section>
</template>

<script setup>
import { ref, watch, onBeforeUnmount } from 'vue'
import request from '@/utils/request'
import useUserStore from '@/store/modules/user'

const user = useUserStore()
const opened = ref(false), sending = ref(false), sessions = ref([]), session = ref('')
const events = ref([]), draft = ref(''), notice = ref('')
let timer, generation = 0
const base = '/assistant/sessions'
const scope = () => 'assistant-session-' + user.id

async function open() {
  try {
    sessions.value = await request.get(base, { suppressErrorMessage: true })
    opened.value = true
    notice.value = ''
    const saved = sessionStorage.getItem(scope())
    if (sessions.value.length) session.value = sessions.value.includes(saved) ? saved : sessions.value[0]
    else await create()
  } catch { notice.value = '暂时无法打开审批会话。' }
}
async function create() {
  if (sending.value) return
  sending.value = true
  try {
    const { sessionId } = await request.post(base)
    sessions.value.unshift(sessionId)
    session.value = sessionId
  } finally { sending.value = false }
}
async function refresh(id, version) {
  try {
    const rows = await request.get(base + '/' + id + '/messages', { suppressErrorMessage: true })
    if (version !== generation) return
    events.value = rows
  } catch {
    if (version !== generation) return
    events.value = []
    notice.value = '当前无法读取会话。'
  }
  if (version === generation) timer = setTimeout(() => refresh(id, version), 2000)
}
watch(session, id => {
  clearTimeout(timer)
  generation++
  events.value = []
  draft.value = notice.value = ''
  if (id) {
    sessionStorage.setItem(scope(), id)
    refresh(id, generation)
  }
})
async function send() {
  if (sending.value || !draft.value.trim()) return
  sending.value = true
  const id = session.value, content = draft.value
  const storageKey = scope() + '/' + id
  try {
    // Retain only the stable input ref and a digest across ambiguous HTTP outcomes.
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(content))
    const digest = Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('')
    const prior = JSON.parse(sessionStorage.getItem(storageKey) || 'null')
    const inputId = prior?.digest === digest ? prior.inputId : crypto.randomUUID()
    sessionStorage.setItem(storageKey, JSON.stringify({ digest, inputId }))
    await request.post(base + '/' + id + '/messages', { inputId, content })
    sessionStorage.removeItem(storageKey)
    draft.value = notice.value = ''
    clearTimeout(timer)
    await refresh(id, ++generation)
  } catch {
    notice.value = '发送确认尚未收到。重发相同内容可核对本次消息。'
  } finally { sending.value = false }
}
onBeforeUnmount(() => { generation++; clearTimeout(timer) })
</script>

<style scoped>
.conversation { margin-top: 24px; padding: 20px; background: var(--app-surface); border: 1px solid var(--app-border); border-radius: 7px; }
header, form { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
h2 { font-size: 20px; margin: 0 auto 0 0; }
.el-select { width: 160px; }
ol { padding: 0; list-style: none; }
li p { white-space: pre-wrap; overflow-wrap: anywhere; }
b { margin-right: 8px; }
</style>
