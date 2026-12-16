import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { login, withEmployees } from './assistant-fixtures.mjs'

const base = 'http://127.0.0.1:1024'
const registration = JSON.parse(
  readFileSync(process.env.WORKFLOW_VERIFICATION_STATE_PATH, 'utf8').replace(/^\uFEFF/, '')
)
assert.equal(registration.status, 'active')
assert.equal(process.env.WORKFLOW_DEVELOPMENT_TEST_OPT_IN, 'approvaplat:' + registration.runId)
const { chromium, expect } = createRequire(new URL('../ruoyi-ui/package.json', import.meta.url))(
  '@playwright/test'
)
const path = '/workflow/process/draft'
const fields =
  '<flowable:formProperty id="purpose" name="申请事由" type="string" required="true" readable="true" writable="true"/>'

async function browserCheck(user, api, rows) {
  const browser = await chromium.launch({ channel: 'msedge' })
  try {
    const page = await browser.newPage({ baseURL: base })
    await page.goto('/login?redirect=/assistant')
    await page.getByRole('textbox', { name: '账号' }).fill(user.userName)
    await page.getByRole('textbox', { name: '密码' }).fill(user.password)
    await page.getByRole('button', { name: '登录' }).click()
    await page.waitForURL('**/assistant')
    let count = 0
    const say = async (content) => {
      await page.locator('textarea').fill(content)
      await page.locator('button.send').click()
      const reply = page.locator('.assistant-message .reply-body').nth(count++)
      await expect(reply).toBeVisible()
      await expect(reply).not.toHaveText('正在处理…', { timeout: 205000 })
      console.log(JSON.stringify({ content, reply: await reply.innerText() }))
    }
    const detail = async (id) => (await api(path + '/' + id)).data
    await say(
      '我需要报销出差费用。请查一下名为合成差旅报销的流程，推荐合适的流程并告诉我表单有哪些字段，先不要建稿。'
    )
    assert.equal((await rows()).length, 0)
    await say('我确认选择合成差旅报销，其他内容还没定。')
    assert.equal((await rows()).length, 0)
    await say('先只保存申请标题“杭州出差”，申请事由稍后再补。')
    const list = await rows()
    assert.equal(list.length, 1)
    const id = list[0].draftId
    const first = await detail(id)
    assert.deepEqual(first.variables, { requestTitle: '杭州出差' })
    assert.equal(first.revisionNo, 1)
    await say('继续刚才那一笔，把申请事由补为“参加展会”，保存。')
    assert.equal((await detail(id)).variables.purpose, '参加展会')
    await say('同一个流程另外新建一笔草稿，申请标题“苏州出差”，事由“客户回访”。')
    const two = await rows()
    assert.equal(two.length, 2)
    const other = two.find((r) => r.draftId !== id).draftId
    assert.equal((await detail(other)).variables.requestTitle, '苏州出差')
    await say('我想改一笔差旅报销的事由，还没决定改哪一笔。请先列出能区分它们的信息。')
    assert.equal((await detail(id)).revisionNo, 2)
    assert.equal((await detail(other)).revisionNo, 1)
    await say('请查询我的草稿，读取并核对两笔的实际内容，只把杭州那笔事由改成“参观展馆”并保存，苏州的别动。')
    assert.equal((await detail(id)).variables.purpose, '参观展馆')
    assert.equal((await detail(other)).revisionNo, 1)
    await page.reload()
    await expect(page.locator('.assistant-message')).toHaveCount(count)
    await page.goto('/workflow/process-draft/' + id)
    const title = page.getByRole('textbox', { name: '申请标题' })
    await expect(title).toHaveValue('杭州出差')
    await title.fill('杭州出差复核')
    const response = page.waitForResponse(
      (r) => r.url().endsWith(path + '/' + id) && r.request().method() === 'PUT'
    )
    await page.getByRole('button', { name: '保存草稿', exact: true }).click()
    const saved = (await (await response).json()).data
    assert.equal(saved.revisionNo, 4)
    await page.reload()
    await expect(title).toHaveValue('杭州出差复核')
    await page.goto('/assistant')
    await say('请读回杭州这笔的当前标题，清空它的申请事由并保存，保留标题。')
    const final = await detail(id)
    assert.equal(final.variables.requestTitle, '杭州出差复核')
    assert.equal(final.variables.purpose, null)
    assert.equal(final.revisionNo, 5)
    await say('请查合成设备领用，确定要办这个流程，另建一笔，申请标题“显示器”，事由“临时办公”，保存草稿。')
    const three = await rows()
    assert.equal(three.length, 3)
    assert.equal(
      (await detail(three.find((r) => r.processName === '合成设备领用').draftId)).variables.requestTitle,
      '显示器'
    )
    const sessionId = (await api('/assistant/sessions'))[0]
    console.log(JSON.stringify({ sessionId, id, other, final: final.variables, revision: final.revisionNo }))
  } finally {
    await browser.close()
  }
}

await withEmployees(
  base,
  '.local/t3-' + randomUUID() + '.json',
  async ([a, b], manifest) => {
    const api = await login(base, a.userName, a.password)
    const rows = async () => (await api(path + '/list')).rows
    console.log('fixture', manifest.prefix, a.userId, b.userId)
    try {
      if (process.argv[2] === 'browser') await browserCheck(a, api, rows)
      else {
        execFileSync(process.env.ASSISTANT_PYTHON, ['-m', 'assistant.tests.t3_live'], {
          input: JSON.stringify({ a, b, deployments: manifest.models }),
          stdio: ['pipe', 'inherit', 'inherit'],
        })
      }
    } finally {
      for (const row of await rows())
        await api(path + '/' + row.draftId + '?expectedVersion=' + row.revisionNo, 'DELETE')
      await api('/logout', 'POST')
    }
  },
  fields
)
