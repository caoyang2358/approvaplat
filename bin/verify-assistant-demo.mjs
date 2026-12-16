// Run through Verify-Assistant-T1.ps1 -Demo Access|Conversation inside its CAPTCHA window.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { randomBytes, randomUUID } from 'node:crypto'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { login } from './assistant-fixtures.mjs'

const mode = process.argv[2]
assert.ok(['Access', 'Conversation'].includes(mode))
const { chromium, expect } = createRequire(new URL('../ruoyi-ui/package.json', import.meta.url))('@playwright/test')
const baseURL = process.env.WORKFLOW_E2E_BASE_URL
assert.equal(new URL(baseURL).origin, 'http://127.0.0.1:11024')
const policy = JSON.parse(readFileSync('.local/assistant-demo/policy.json', 'utf8'))
assert.equal(policy.mode, 'synthetic-demo')
const browser = await chromium.launch({ channel: 'msedge' })
try {
  async function openAssistant(username, password) {
    const page = await browser.newPage({ baseURL, serviceWorkers: 'block' })
    await page.goto('/login?redirect=/index')
    await page.getByPlaceholder('账号', { exact: true }).fill(username)
    await page.getByPlaceholder('密码', { exact: true }).fill(password)
    const identity = page.waitForResponse(r => r.url().endsWith('/getInfo'))
    await page.locator('button.login-button').click()
    const { user: employee, roles, permissions } = await (await identity).json()
    assert.equal(employee.userName, username)
    const overview = page.waitForResponse(r => r.url().endsWith('/assistant/conversations'))
    await page.getByRole('navigation', { name: '快捷入口' }).getByRole('link', { name: '审批助手' }).click()
    const info = await (await overview).json()
    assert.equal(info.assistantAvailable, true)
    await expect(page.locator('.new-chat')).toBeEnabled()
    return { page, info, employee, roles, permissions }
  }

  const { page, info, employee } = await openAssistant(process.env.DEMO_USERNAME, process.env.DEMO_PASSWORD)
  assert.equal(employee.userId, policy.employeeId)
  assert.equal(info.modelUseAllowed, true)
  await expect(page.getByText('本机演示仅可输入合成素材', { exact: false })).toBeVisible()
  let sessionId = info.sessions[0]?.sessionId
  const events = []
  let readPair
  if (mode === 'Conversation') {
    const newSession = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/assistant/sessions'))
    await page.locator('.new-chat').click()
    sessionId = (await (await newSession).json()).sessionId
    assert.match(sessionId, /^[a-f0-9-]{36}$/)
    await expect(page.locator('.history-item[aria-current="true"]')).toContainText('新对话')
    for (const [index, input] of [
      '请查一下我能发起的流程，按名称查询“合成审批演示流程”。',
      '刚才查到的流程叫什么？请回顾上一次的结果。',
    ].entries()) {
      await page.getByRole('textbox', { name: '给审批助手的消息' }).fill(input)
      const accepted = page.waitForResponse(r => r.request().method() === 'POST' &&
        r.url().endsWith('/assistant/sessions/' + sessionId + '/messages'))
      await page.getByRole('button', { name: '发送', exact: true }).click()
      const event = await (await accepted).json()
      assert.equal(event.sessionId, sessionId)
      events.push(event.eventId)
      await expect(page.locator('.assistant-message .reply-body').nth(index)).toContainText('合成审批演示流程', { timeout: 185_000 })
    }
    await page.reload()
    await expect(page.locator('.assistant-message .reply-body')).toHaveCount(2)
    await expect(page.locator('.assistant-message .reply-body').last()).toContainText('合成审批演示流程')
    const snapshot = JSON.parse(execFileSync('.local/t1-venv/Scripts/python.exe', [
      '-m', 'assistant.tests.read_thread_evidence', '.local/assistant-t1/fixture.sqlite', sessionId,
    ], { encoding: 'utf8', env: { ...process.env, PYTHONUTF8: '1' } }))
    assert.equal(snapshot.threadId, sessionId)
    const messages = snapshot.state.messages
    assert.deepEqual(messages.filter(m => m.role === 'user').map(m => m.id), events)
    const calls = messages.flatMap(m => m.toolCalls ?? [])
    const read = messages.find(m => m.role === 'tool' &&
      calls.some(c => c.name === 'list_startable_processes' && c.id === m.toolCallId) &&
      m.result?.items?.some(row => policy.deploymentIds.includes(row.deploymentId)))
    assert.ok(read, 'Expected a paired MCP read of the retained synthetic deployment')
    const { definitionId, deploymentId } = read.result.items.find(row => policy.deploymentIds.includes(row.deploymentId))
    readPair = { definitionId, deploymentId, callId: read.toolCallId }
  }
  let denialChecked = false
  let noRoleChecked = false
  if (process.env.WORKFLOW_E2E_USERNAME && process.env.WORKFLOW_E2E_PASSWORD) {
    const other = await openAssistant(process.env.WORKFLOW_E2E_USERNAME, process.env.WORKFLOW_E2E_PASSWORD)
    assert.equal(other.info.modelUseAllowed, false)
    assert.ok(!other.info.sessions.some(row => row.sessionId === sessionId))
    await expect(other.page.getByText('仅允许合成演示素材', { exact: false })).toBeVisible()
    await other.page.getByRole('textbox', { name: '给审批助手的消息' }).fill('合成测试')
    await expect(other.page.getByRole('button', { name: '发送', exact: true })).toBeDisabled()
    denialChecked = true
    if (mode === 'Access') {
      const admin = await login(baseURL, process.env.WORKFLOW_E2E_USERNAME, process.env.WORKFLOW_E2E_PASSWORD)
      const username = 't2_' + randomUUID().replaceAll('-', '').slice(0, 16)
      const password = randomBytes(12).toString('base64url') + 'Z9!a'
      let created = false
      try {
        await admin('/system/user', 'POST', { userName: username, nickName: '合成无角色员工', roleIds: [], status: '0', password })
        created = true
        const unassigned = await openAssistant(username, password)
        assert.deepEqual(unassigned.roles, [])
        assert.deepEqual(unassigned.permissions, [])
        assert.equal(unassigned.info.modelUseAllowed, false)
        assert.deepEqual(unassigned.info.sessions, [])
        await expect(unassigned.page.getByText('仅允许合成演示素材', { exact: false })).toBeVisible()
        noRoleChecked = true
      } finally {
        try {
          if (created) {
            const exact = async () => (await admin('/system/user/list?userName=' + username)).rows.filter(u => u.userName === username)
            const rows = await exact()
            assert.equal(rows.length, 1)
            await admin('/system/user/' + rows[0].userId, 'DELETE')
            assert.deepEqual(await exact(), [])
          }
        } finally { await admin('/logout', 'POST') }
      }
    }
  }
  console.log(JSON.stringify({ mode, employeeId: employee.userId, sessionId, eventIds: events, readPair, denialChecked, noRoleChecked }))
} finally {
  await browser.close()
}
