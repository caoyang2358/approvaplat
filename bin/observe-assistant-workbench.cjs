// Run against the local deployment with two ordinary test logins in separate browser contexts.
const assert = require('node:assert/strict')
const { createRequire } = require('node:module')
const { resolve } = require('node:path')
const fromUi = createRequire(resolve(__dirname, '../ruoyi-ui/package.json'))
const { chromium, expect } = fromUi('@playwright/test')
const baseURL = process.env.WORKFLOW_E2E_BASE_URL || 'http://127.0.0.1:1024'
const api = '/prod-api'
const list = '/workflow/process/list'
const form = '/workflow/process/getProcessForm'
const samplePrefix = process.env.ASSISTANT_SAMPLE_PREFIX || 't0_261202'
const expenseKey = samplePrefix + '_expense'
const manualKey = samplePrefix + '_select'
const interactive = process.argv.includes('--interactive-login')

async function withResponse(page, path, action) {
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === api + path,
      { timeout: interactive && ['/login', '/getInfo'].includes(path) ? 120000 : 30000 }),
    action()
  ])
  assert.ok(response.ok(), path + ' HTTP ' + response.status())
  const body = await response.json()
  assert.equal(body.code, 200, path + ' code ' + body.code)
  return body
}

// The second scan uses the original page's GET endpoints, with two rows per page.
async function originalRequest(page, path, method = 'GET') {
  return page.evaluate(async ({ path, method }) => {
    const cookie = document.cookie.split('; ').find(c => c.startsWith('Admin-Token='))
    if (!cookie) throw new Error('Employee session missing')
    const response = await fetch('/prod-api' + path, {
      method, redirect: 'error', headers: { Authorization: 'Bearer ' + decodeURIComponent(cookie.slice(12)) }
    })
    return response.json()
  }, { path, method })
}

async function allPages(read) {
  const rows = []
  let total
  let pages = 0
  do {
    const part = await read(++pages)
    assert.equal(part.code, 200)
    assert.ok(Number.isSafeInteger(part.total) && part.total >= 0 && Array.isArray(part.rows))
    if (total === undefined) total = part.total
    assert.equal(part.total, total, 'catalog total changed while paging')
    assert.ok(!total || part.rows.length, 'incomplete page')
    rows.push(...part.rows)
    assert.ok(rows.length <= total)
  } while (rows.length < total)
  assert.equal(new Set(rows.map(r => r.definitionId)).size, total, 'duplicate definition')
  return { rows, pages }
}

async function observe(browser, label, deniedTarget) {
  const context = await browser.newContext({ baseURL })
  const page = await context.newPage()
  const counts = { list: 0, form: 0, workflowGet: 0, workflowWrite: 0 }
  page.on('request', req => {
    const path = new URL(req.url()).pathname
    if (!path.startsWith(api + '/workflow/')) return
    if (req.method() === 'GET') counts.workflowGet++
    else counts.workflowWrite++
    if (path === api + list) counts.list++
    if (path === api + form) counts.form++
  })
  let loggedIn = false
  try {
    const captcha = await withResponse(page, '/captchaImage', () => page.goto('/login?redirect=/index'))
    if (captcha.captchaEnabled && !interactive) throw new Error('Use --interactive-login to enter the enabled captcha in Edge')
    await page.getByPlaceholder('账号', { exact: true }).fill(process.env['T0_' + label + '_USER'])
    await page.getByPlaceholder('密码', { exact: true }).fill(process.env['T0_' + label + '_PASSWORD'])
    const info = await withResponse(page, '/getInfo', async () => {
      const submit = () => page.locator('button.login-button').click()
      if (captcha.captchaEnabled) {
        await page.getByPlaceholder('验证码').focus()
        console.error('Enter the captcha and click 登录 in the browser for employee ' + label)
      }
      await withResponse(page, '/login', captcha.captchaEnabled ? () => Promise.resolve() : submit)
      loggedIn = true
    })
    assert.equal(info.user.userName, process.env['T0_' + label + '_USER'])
    assert.ok(!info.roles.includes('admin') && !info.permissions.includes('*:*:*'))
    const catalog = await allPages(async n => {
      const data = await withResponse(page, list, () => n === 1
        ? page.goto('/office/create') : page.locator('.pagination-container .btn-next').click())
      await expect(page.locator('.workflow-process-list .el-table__body-wrapper tbody tr')).toHaveCount(data.rows.length)
      return data
    })
    const paged = await allPages(n => originalRequest(page, list + '?pageSize=2&pageNum=' + n))
    const ids = rows => rows.map(r => [r.definitionId, r.deploymentId])
    assert.deepEqual(ids(catalog.rows), ids(paged.rows))
    const deployments = []
    for (const row of catalog.rows) {
      const result = await withResponse(page, form, () => page.goto('/workflow/process-start/' +
        encodeURIComponent(row.definitionId) + '?deploymentId=' + encodeURIComponent(row.deploymentId)))
      assert.equal(result.data.definitionId, row.definitionId)
      assert.equal(result.data.deploymentId, row.deploymentId)
      const slots = result.data.startMultiInstanceAssignments
      assert.ok(Array.isArray(slots), 'missing deployment selection evidence')
      await expect(page.locator('.process-start-page__form')).toBeVisible()
      await expect(page.locator('.process-start-page__assignments .el-select')).toHaveCount(slots.length)
      deployments.push({ key: row.processKey, definitionId: row.definitionId, deploymentId: row.deploymentId,
        version: row.version, selectionFields: slots.length })
    }
    for (const suffix of ['travel', 'equipment', 'select']) {
      const row = deployments.find(d => d.key === samplePrefix + '_' + suffix)
      assert.ok(row, 'missing sample ' + suffix)
      assert.equal(row.selectionFields, row.key === manualKey ? 1 : 0)
    }
    const expense = deployments.find(d => d.key === expenseKey)
    let selected
    if (expense && process.env.ASSISTANT_SAMPLE_PREFIX) {
      await withResponse(page,list,()=>page.goto('/office/create'))
      const row=page.locator('.workflow-process-list .el-table__body-wrapper tbody tr')
        .filter({hasText:'合成差旅报销'})
      const clicked=await withResponse(page,form,()=>row.getByRole('button').first().click())
      assert.equal(clicked.data.definitionId,expense.definitionId)
      assert.equal(clicked.data.deploymentId,expense.deploymentId)
      selected={type:'process_selected',definitionId:clicked.data.definitionId,deploymentId:clicked.data.deploymentId}
    }
    let denial
    if (label === 'A') assert.equal(expense?.selectionFields, 0)
    else {
      assert.equal(expense, undefined)
      const params = new URLSearchParams({ definitionId: deniedTarget.definitionId, deploymentId: deniedTarget.deploymentId })
      const result = await originalRequest(page, form + '?' + params)
      assert.equal(result.code, 403)
      assert.ok(result.data == null)
      denial = result.code
    }
    assert.equal(counts.workflowWrite, 0)
    return { employee: label, roles: info.roles.sort(), uiPages: catalog.pages, smallPages: paged.pages,
      deployments, denial, counts, selected }
  } finally {
    try {
      if (loggedIn) assert.equal((await originalRequest(page, '/logout', 'POST')).code, 200)
    } finally { await context.close() }
  }
}

async function main() {
  for (const name of ['T0_A_USER', 'T0_A_PASSWORD', 'T0_B_USER', 'T0_B_PASSWORD']) assert.ok(process.env[name], name + ' required')
  assert.notEqual(process.env.T0_A_USER, process.env.T0_B_USER)
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge', headless: !interactive })
  try {
    const a = await observe(browser, 'A')
    const b = await observe(browser, 'B', a.deployments.find(d => d.key === expenseKey))
    assert.notDeepEqual(a.roles, b.roles)
    console.log(JSON.stringify({ browser: browser.version(), employees: [a, b] }, null, 2))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error.message); process.exitCode = 1 })
