<template>
  <section ref="panel" class="review" aria-label="申请审阅">
    <header>
      <h3>{{ display.processName }}</h3>
      <span>{{ state }}</span>
    </header>
    <dl v-if="readable">
      <template v-if="hasKey"><dt>业务编号</dt><dd>{{ display.businessKey }}</dd></template>
      <template v-for="{ key, label, displayValue: value } in display.fields" :key="key">
        <dt>{{ label || key }}</dt>
        <dd>
          <span v-if="value.empty" class="empty">未填写</span>
          <ul v-else-if="value.items"><li v-for="(item, i) in value.items" :key="i">{{ item }}</li></ul>
          <template v-else>{{ value.text }}</template>
        </dd>
      </template>
    </dl>
    <p v-else role="alert">此卡片无法完整展示申请内容。{{ clicked ? '请核对原申请结果。' : '请重新请求审阅。' }}</p>
    <p v-if="feedback?.reply">{{ feedback.reply }}</p>
    <p v-else-if="feedback?.message">{{ feedback.message }}</p>
    <p v-if="issue" role="alert">{{ issue }}</p>
    <footer v-if="canConfirm || pending || succeeded || feedback?.instanceId">
      <div v-if="canConfirm">
        <p>请核对整份申请，确认后将正式发起审批。</p>
        <p>有效至 {{ expiry }}</p>
      </div>
      <router-link v-if="feedback?.instanceId" :to="'/workflow/process-detail/' + feedback.instanceId">查看流程详情</router-link>
      <el-button v-else type="primary" :loading="busy" :disabled="!presentation || !!issue"
        @click="confirm">{{ succeeded ? '获取流程详情入口' : pending ? '核对提交结果' : '确认提交' }}</el-button>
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
const hasKey = !!display.businessKey?.trim()
// Older immutable cards contain raw scalars or serialized hints. Never reinterpret them for authorization.
const readable = verifiedEmpty && display.fields.every(({ displayValue: value }) =>
  value && Object.keys(value).length === 1 && (value.empty === true || typeof value.text === 'string' ||
    (Array.isArray(value.items) && value.items.length && value.items.every(item => typeof item === 'string'))))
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
const canConfirm = computed(() => readable && !clicked.value && props.card.valid)
const state = computed(() => labels[feedback.value?.outcome] || (pending.value ? '结果待确认'
  : canConfirm.value ? '待确认' : readable ? '已失效' : '需重新审阅'))

onMounted(async () => {
  if (!canConfirm.value && !pending.value && !succeeded.value) return
  try {
    if (!verifiedEmpty) throw new Error()
    await nextTick()
    await new Promise(resolve => requestAnimationFrame(resolve))
    if (!panel.value?.getClientRects().length ||
        (readable && panel.value.querySelectorAll('dd').length !== display.fields.length + Number(hasKey)))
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
  background: var(--app-surface); max-width: 560px; overflow-wrap: anywhere; line-height: 1.6; }
header, footer { display: flex; justify-content: space-between; gap: 12px; align-items: center; flex-wrap: wrap; }
h3 { margin: 0; font-size: 18px; font-weight: 600; }
header span { color: var(--el-color-primary); background: var(--el-color-primary-light-9);
  border-radius: 6px; padding: 2px 9px; font-size: 13px; }
dl { display: grid; grid-template-columns: minmax(5em, 24%) minmax(0, 1fr); gap: 12px 16px;
  border-top: 1px solid var(--el-border-color-lighter); margin: 14px 0 0; padding: 16px 0 0; }
dt, p, .empty { color: var(--el-text-color-regular); }
dd { margin: 0; white-space: pre-wrap; font-variant-numeric: tabular-nums; }
ul { padding-left: 1.2em; margin: 0; list-style: disc; }
footer { border-top: 1px solid var(--el-border-color-lighter); margin-top: 16px; padding-top: 14px; }
footer > :last-child { margin-left: auto; }
p { margin: 10px 0 0; font-size: 13px; }
footer p { margin: 0; }
footer p + p { margin-top: 3px; font-size: 12px; }
a { color: var(--el-color-primary); }
@media (max-width: 600px) {
  .review { padding: 14px; }
  dl { grid-template-columns: minmax(0, 1fr); gap: 4px; }
  dt:not(:first-child) { margin-top: 8px; }
}
</style>
