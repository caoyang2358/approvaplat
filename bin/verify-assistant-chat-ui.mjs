// Run against the built local workbench. All API responses are synthetic.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const { chromium, expect } = createRequire(new URL('../ruoyi-ui/package.json', import.meta.url))('@playwright/test')
const baseURL = process.env.WORKFLOW_E2E_BASE_URL || 'http://127.0.0.1:1024'
const browser = await chromium.launch({ channel: 'msedge' })
try {
  const context = await browser.newContext({ baseURL, serviceWorkers: 'block' })
  await context.addCookies([{ name: 'Admin-Token', value: 'synthetic-ui-only', url: baseURL }])
  const page = await context.newPage()
  const day = (daysAgo) => {
    const date = new Date()
    date.setDate(date.getDate() - daysAgo)
    return date.getTime()
  }
  const activity = { a: day(0), b: day(1), week: day(7), month: day(30), old: day(31) }
  const rows = {
    a: [{ eventId: 'e1', content: '第一笔合成提问', reply: '第一笔合成答复', closed: true }],
    b: [{ eventId: 'e2', content: '第二笔合成提问', reply: '第二笔合成答复', closed: true }]
  }
  for (const id of ['week', 'month', 'old']) rows[id] = [{ content: id }]
  let modelUseAllowed = true, posts = 0
  await context.route('**/prod-api/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/prod-api', '')
    const method = route.request().method()
    const messages = /^\/assistant\/sessions\/([^/]+)\/messages$/.exec(path)
    let data = { code: 200, data: [] }
    if (path === '/getInfo') {
      data = { code: 200, user: {userName: 'fixture', nickName: '合成', userId: 5}, roles: ['employee'], permissions: [] }
    } else if (path === '/assistant/conversations') {
      data = { assistantAvailable: true, modelUseAllowed,
        modelUseReason: modelUseAllowed ? '' : '当前运行环境的数据使用政策未允许将会话内容发送给模型。',
        sessions: Object.entries(rows).map(([sessionId, items]) => ({
          sessionId, title: items[0].content, lastActivityAt: activity[sessionId]
        })).sort((a, b) => b.lastActivityAt - a.lastActivityAt) }
    } else if (method === 'POST') {
      assert.ok(modelUseAllowed)
      assert.equal(path, posts === 0 ? '/assistant/sessions/b/messages' : '/assistant/sessions/messages')
      const id = messages?.[1] || 'c'
      const eventId = 'sent-' + ++posts
      const { content } = route.request().postDataJSON()
      activity[id] = Date.now()
      rows[id] = [...(rows[id] || []), { eventId, content, reply: '合成回答', closed: true }]
      data = { sessionId: id, eventId }
    } else if (messages) {
      data = rows[messages[1]]
    }
    await route.fulfill({ json: data })
  })
  await page.goto('/index')
  await page.getByRole('navigation', {name: '快捷入口'}).getByRole('link', {name: '审批助手'}).click()
  await expect(page).toHaveURL(/\/assistant$/)
  const transcript = page.locator('.conversation')
  await expect(transcript).toContainText('第一笔合成答复')
  await page.getByRole('button', {name: /第二笔合成提问/}).click()
  await expect(transcript).toContainText('第二笔合成答复')
  await expect(transcript).not.toContainText('第一笔')
  await page.reload()
  await expect(transcript).toContainText('第二笔合成答复')
  await expect(page.locator('.history-group h3')).toHaveText(['今天', '昨天', '过去 7 天', '过去 30 天', '更早'])
  const box = page.getByRole('textbox', {name: '给审批助手的消息'})
  await box.fill('继续第二笔')
  await box.press('Enter')
  await expect(page.locator('.history-item').first()).toHaveText('第二笔合成提问')
  await expect(page.locator('.history-group h3')).toHaveText(['今天', '过去 7 天', '过去 30 天', '更早'])
  const newChat = page.getByRole('button', {name: '新建会话'})
  await newChat.click()
  await newChat.click()
  await page.reload()
  await expect(page.locator('.welcome')).toBeVisible()
  await expect(page.locator('.history-item')).toHaveCount(5)
  assert.equal(posts, 1)
  await box.fill('第三笔合成提问')
  await box.press('Enter')
  await expect(transcript).toContainText('合成回答')
  await expect(page.locator('.history-item').first()).toHaveText('第三笔合成提问')
  // A closed first event with no model reply is still an accepted conversation.
  rows.c[0].reply = null
  await page.reload()
  await expect(transcript).toContainText('本轮已结束')
  await expect(page.locator('.history-item[aria-current="true"]')).toHaveText('第三笔合成提问')
  await page.setViewportSize({width: 390, height: 844})
  await page.getByRole('button', {name: '历史对话', exact: true}).click()
  await page.getByRole('button', {name: /第一笔合成提问/}).click()
  await expect(transcript).toContainText('第一笔合成答复')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  modelUseAllowed = false
  await page.reload()
  await expect(box).toBeEnabled()
  await expect(page.locator('.new-chat')).toBeEnabled()
  await expect(page.getByRole('button', {name: '发送'})).toBeDisabled()
  await expect(page.getByRole('status').filter({hasText: '数据使用政策'})).toBeVisible()
  await expect(transcript).toContainText('第一笔合成答复')
  assert.equal(posts, 2)
  console.log('PASS built desktop and mobile UI: navigation, history, sending, and explicit model data policy')
} finally {
  await browser.close()
}
