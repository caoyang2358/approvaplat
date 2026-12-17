<template>
  <section ref="panel" class="review" aria-label="申请审阅">
    <header><strong>申请审阅</strong><span>{{ state }}</span></header>
    <h3>{{ display.processName }}</h3>
    <dl>
      <dt>业务编号</dt><dd>{{ display.businessKey ?? '未填写' }}</dd>
      <template v-for="field in display.fields" :key="field.key">
        <dt>{{ field.label || field.key }}</dt><dd>{{ format(field.displayValue) }}</dd>
      </template>
      <dt>随单附件</dt><dd>{{ verifiedEmpty ? '无' : '无法完整展示，禁止提交' }}</dd>
    </dl>
    <p v-if="feedback?.reply">{{ feedback.reply }}</p>
    <p v-else-if="feedback?.message">{{ feedback.message }}</p>
    <p v-else-if="!clicked && card.valid">请核对整份申请。点击后将正式发起审批。<br>有效至 {{ expiry }}</p>
    <p v-if="issue" role="alert">{{ issue }}</p>
    <footer>
      <router-link v-if="feedback?.instanceId" :to="'/workflow/process-detail/' + feedback.instanceId">查看流程详情</router-link>
      <el-button v-else-if="pending || succeeded || (!clicked && card.valid)" type="primary" :loading="busy"
        :disabled="!presentation || !!issue" @click="confirm">{{ succeeded ? '获取流程详情入口' : pending ? '核对提交结果' : '确认提交' }}</el-button>
    </footer>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import request from '@/utils/request'

const props = defineProps({ card: { type: Object, required: true }, session: { type: String, required: true } })
const content = props.card.content
const display = content.display
const verifiedEmpty = [display.includedFiles, display.excludedFiles].every(files => Array.isArray(files) && !files.length)
const path = '/assistant/sessions/' + props.session + '/reviews/' + content.reviewId
const panel = ref(null), presentation = ref(''), busy = ref(false), issue = ref(''), result = ref(null)
const expiry = new Date(content.expiresAt).toLocaleString('zh-CN', { hour12: false })
const feedback = computed(() => labels[result.value?.outcome] ? result.value
  : labels[props.card.feedback?.outcome] ? props.card.feedback : result.value ?? props.card.feedback)
const succeeded = computed(() => ['succeeded','superseded'].includes(feedback.value?.outcome))
const clicked = computed(() => props.card.clicked || !!feedback.value)
const labels = { succeeded: '已发起', superseded: '已由其他入口发起', rejected: '未发起，请重新审阅',
  confirmed_not_started: '原操作已关闭' }
const pending = computed(() => clicked.value && !labels[feedback.value?.outcome])
const state = computed(() => labels[feedback.value?.outcome] || (pending.value ? '结果待确认' : props.card.valid ? '待确认' : '已失效'))
const format = value => value === null ? '（空值）' : value === '' ? '（空字符串）' :
  typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value)

onMounted(async () => {
  if (!props.card.valid && !pending.value && !succeeded.value) return
  try {
    if (!verifiedEmpty) throw new Error()
    await nextTick()
    await new Promise(resolve => requestAnimationFrame(resolve))
    if (!panel.value?.getClientRects().length || panel.value.querySelectorAll('dd').length !== display.fields.length + 2)
      throw new Error()
    const shown = await request.post(path + '/present', { inputId: crypto.randomUUID() }, { suppressErrorMessage: true })
    presentation.value = shown.presentationEventId
    if (!presentation.value) throw new Error()
  } catch { issue.value = '暂时无法确认完整展示，请重新打开申请。' }
})
async function confirm() {
  if (busy.value || !presentation.value) return
  busy.value = true
  try {
    const data = await request.post(path + '/click', {
      inputId: crypto.randomUUID(), presentationEventId: presentation.value
    }, { timeout: 45000, suppressErrorMessage: true })
    if (succeeded.value && !data.instanceId) issue.value = '当前无法获取流程详情，请在原平台核对。'
    else result.value = data
  } catch (error) {
    if (error.code === 409 || error.response?.status === 409) issue.value = '申请已变化或不可提交，请核对原申请。'
    else issue.value = '未取得确定回执，请主动核对原申请，勿重复提交。'
  } finally { busy.value = false }
}
</script>

<style scoped>
.review { margin: 16px 0; padding: 18px 20px; border: 1px solid var(--el-border-color); border-radius: 14px;
  background: var(--app-surface); max-width: 560px; overflow-wrap: anywhere; }
header, footer { display: flex; justify-content: space-between; align-items: center; }
footer { justify-content: flex-end; }
header span, a { color: var(--el-color-primary); }
h3 { margin: 12px 0; font-size: 18px; }
dl { border-block: 1px solid var(--el-border-color-lighter); display: grid; padding: 14px 0;
  grid-template-columns: minmax(5em, 28%) 1fr; gap: 12px; }
dd { margin: 0; white-space: pre-wrap; }
dt, p { color: var(--el-text-color-secondary); }
p { font-size: 13px; line-height: 1.65; }
</style>
