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
  const rows = {
    a: [{ eventId: 'e1', content: '第一笔合成提问', reply: '第一笔合成答复', closed: true }],
    b: [{ eventId: 'e2', content: '第二笔合成提问', reply: '第二笔合成答复', closed: true }]
  }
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
        sessionId, title: items[0]?.content, createdAt: '2026-12-03T12:00:00Z'
      })) }
    } else if (path === '/assistant/sessions' && method === 'POST') {
      rows.c = []
      data = { sessionId: 'c' }
    } else if (messages) {
      const history = rows[messages[1]]
      if (method === 'POST') {
        assert.ok(modelUseAllowed)
        posts++
        history.push({eventId: 'e3', content: route.request().postDataJSON().content, reply: '合成回答', closed: true})
      }
      data = history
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
  await page.getByRole('button', {name: '新建会话'}).click()
  const box = page.getByRole('textbox', {name: '给审批助手的消息'})
  await box.fill('第三笔合成提问')
  await box.press('Enter')
  await expect(transcript).toContainText('合成回答')
  await expect(page.getByRole('button', {name: /第三笔合成提问/})).toBeVisible()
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
  assert.equal(posts, 1)
  console.log('PASS built desktop and mobile UI: navigation, history, sending, and explicit model data policy')
} finally {
  await browser.close()
}
