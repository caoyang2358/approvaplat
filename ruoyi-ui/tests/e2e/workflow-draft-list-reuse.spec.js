import { test, expect, openPage, settleResponse } from './fixtures/page-host.js'

const draftRow = name => ({ draftId: 'draft-a', processName: name, processDefinitionVersion: 1,
  status: 'ACTIVE', submittable: true, revisionNo: 1, updateTime: '2026-11-25 16:00:00' })
const listPath = '/workflow/process/draft/list'

test('cached draft list reloads saved drafts on return without duplicating its first read', async ({ page, componentHost }) => {
  let drafts = []
  const calls = await openPage(page, componentHost, 'workflow/work/draft', async ({ path, reply }) => {
    if (path !== listPath) return false
    await reply({ rows: drafts, total: drafts.length })
    return true
  }, { keepAlive: 'true' })
  const reads = () => calls.filter(call => call.path === listPath)
  await expect(page.locator('.el-table__empty-text')).toBeVisible()
  expect(reads()).toHaveLength(1)

  await page.getByRole('button', { name: '切换缓存激活', exact: true }).click()
  await expect(page.locator('.workflow-draft-list')).toHaveCount(0)
  // A draft was saved on another page while the list remained in KeepAlive.
  drafts = [draftRow('新保存的请假申请')]
  await page.getByRole('button', { name: '切换缓存激活', exact: true }).click()
  await expect(page.getByRole('cell', { name: '新保存的请假申请', exact: true })).toBeVisible()
  expect(reads()).toHaveLength(2)
})

test('returning before the initial draft read settles starts a fresh read and ignores the old result', async ({ page, componentHost }) => {
  let releaseInitial, reads = 0
  await openPage(page, componentHost, 'workflow/work/draft', async ({ path, reply }) => {
    if (path !== listPath) return false
    const read = ++reads
    if (read === 1) await new Promise(resolve => { releaseInitial = resolve })
    await reply({ rows: [draftRow(read === 1 ? '过期草稿结果' : '回页后的最新草稿')], total: 1 })
    return true
  }, { keepAlive: 'true' })
  await expect.poll(() => Boolean(releaseInitial)).toBe(true)
  await page.getByRole('button', { name: '切换缓存激活', exact: true }).click()
  await expect(page.locator('.workflow-draft-list')).toHaveCount(0)
  await page.getByRole('button', { name: '切换缓存激活', exact: true }).click()
  await expect(page.getByRole('cell', { name: '回页后的最新草稿', exact: true })).toBeVisible()
  expect(reads).toBe(2)

  const response = page.waitForResponse(value => value.url().includes(listPath)
    && value.request().method() === 'GET')
  releaseInitial()
  await settleResponse(page, response)
  await expect(page.getByRole('cell', { name: '过期草稿结果', exact: true })).toHaveCount(0)
  await expect(page.getByRole('cell', { name: '回页后的最新草稿', exact: true })).toBeVisible()
})

test('draft list without KeepAlive still loads on its first visit', async ({ page, componentHost }) => {
  const calls = await openPage(page, componentHost, 'workflow/work/draft', async ({ path, reply }) => {
    if (path !== listPath) return false
    await reply({ rows: [draftRow('首次加载草稿')], total: 1 })
    return true
  })
  await expect(page.getByRole('cell', { name: '首次加载草稿', exact: true })).toBeVisible()
  expect(calls.filter(call => call.path === listPath)).toHaveLength(1)
})
