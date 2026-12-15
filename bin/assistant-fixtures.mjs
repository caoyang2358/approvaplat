// Invoked by the registered T2 verifier inside its restored-in-finally CAPTCHA window.
import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { bpmn } from '../ruoyi-ui/tests/e2e/fixtures/draft-bpmn.js'

export async function withEmployees(base, manifestPath, verify, formFields = '') {
  const admin = await login(base, process.env.WORKFLOW_E2E_USERNAME, process.env.WORKFLOW_E2E_PASSWORD)
  const prefix = 't2_' + randomUUID().replaceAll('-', '').slice(0, 14)
  const manifest = { prefix, users: [], models: [], categoryId: null }
  const save = () => writeFileSync(manifestPath, JSON.stringify(manifest, null, 2))
  // A surviving manifest identifies exactly which objects need manual recovery.
  writeFileSync(manifestPath, JSON.stringify(manifest), { flag: 'wx' })
  const employees = []
  try {
    const { roles } = await admin('/system/user/')
    const role = (key) => {
      const rows = roles.filter((r) => r.roleKey === key)
      assert.equal(rows.length, 1)
      return rows[0].roleId
    }
    for (const label of ['A', 'B']) {
      const userName = prefix + label.toLowerCase(),
        password = randomBytes(11).toString('base64url') + 'a2!'
      const roleIds = [role('workflow_starter')]
      if (label === 'A') roleIds.push(role('workflow_approver'))
      await admin('/system/user', 'POST', {
        userName,
        nickName: 'T2合成员工' + label,
        password,
        roleIds,
        status: '0',
      })
      const users = (await admin('/system/user/list?userName=' + userName)).rows.filter(
        (u) => u.userName === userName
      )
      assert.equal(users.length, 1)
      manifest.users.push({ userId: users[0].userId, userName })
      employees.push({ ...manifest.users.at(-1), password, label })
      save()
    }
    await admin('/workflow/category', 'POST', { code: prefix, categoryName: 'T2合成分类' })
    const cats = (await admin('/workflow/category/list?code=' + prefix)).rows.filter((c) => c.code === prefix)
    assert.equal(cats.length, 1)
    manifest.categoryId = cats[0].categoryId
    save()
    const a = employees[0].userId
    for (const [suffix, label] of [
      ['travel', '出差申请'],
      ['expense', '差旅报销'],
      ['equipment', '设备领用'],
      ['select', '自选会签'],
    ]) {
      const key = prefix + '_' + suffix,
        name = '合成' + label
      let xml = bpmn(key).replace('草稿整链回归', name)
      if (suffix === 'expense')
        xml = xml
          .replace('value="PUBLIC"', 'value="USERS"')
          .replace(
            'name="approva.startScope.targetIds" value=""',
            'name="approva.startScope.targetIds" value="' + a + '"'
          )
      if (suffix === 'equipment' || suffix === 'select') {
        const configured = suffix === 'equipment'
        const props = configured
          ? '<extensionElements><flowable:properties>' +
            '<flowable:property name="approva.multiInstance.identityType" value="USER"/>' +
            '<flowable:property name="approva.multiInstance.identityIds" value="' +
            a +
            '"/></flowable:properties></extensionElements>'
          : ''
        const collection = configured ? 'getConfiguredUserIds' : 'getStartUserIds'
        xml = xml.replace(
          /<userTask id="review"[\s\S]*?<\/userTask>/,
          '<userTask id="review" name="审批">' +
            props +
            '<multiInstanceLoopCharacteristics isSequential="false" flowable:collection="${multiInstanceHandler.' +
            collection +
            '(execution)}" flowable:elementVariable="assignee"><completionCondition>${nrOfCompletedInstances == nrOfInstances}</completionCondition></multiInstanceLoopCharacteristics></userTask>'
        )
      }
      if (formFields) xml = xml.replace('</extensionElements></startEvent>', formFields + '</extensionElements></startEvent>')
      const model = (
        await admin('/workflow/model', 'POST', {
          modelKey: key,
          modelName: name,
          category: prefix,
          formType: 2,
        })
      ).data
      const item = { key, modelId: model.modelId }
      manifest.models.push(item)
      save()
      const revision = (await admin('/workflow/model/' + item.modelId)).data.revision
      await admin('/workflow/model/save', 'POST', {
        modelId: item.modelId,
        expectedRevision: revision,
        bpmnXml: xml,
      })
      item.deploymentId = (
        await admin('/workflow/model/deploy?modelId=' + item.modelId, 'POST')
      ).data.deploymentId
      save()
    }
    await verify(employees, manifest, admin)
  } finally {
    try {
      await cleanupFixture(admin, manifestPath)
    } finally {
      await admin('/logout', 'POST')
    }
  }
}

export async function cleanupFixture(admin, manifestPath) {
  const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
  if (manifest.cleaned) return
  assert.match(manifest.prefix, /^t2_[a-f0-9]{14}$/)
  for (const item of manifest.models.toReversed()) {
    assert.ok(item.key.startsWith(manifest.prefix + '_'))
    if (item.deploymentId) {
      const find = async () =>
        (await admin('/workflow/deploy/publishList?processKey=' + item.key)).rows.some(
          (d) => d.deploymentId === item.deploymentId
        )
      if (await find()) await admin('/workflow/deploy/' + item.deploymentId, 'DELETE')
      assert.ok(!(await find()))
    }
    const exists = async () =>
      (await admin('/workflow/model/list?modelKey=' + item.key)).rows.some(
        (row) => row.modelId === item.modelId
      )
    if (await exists()) await admin('/workflow/model/' + item.modelId, 'DELETE')
    assert.ok(!(await exists()))
  }
  const categories = (await admin('/workflow/category/list?code=' + manifest.prefix)).rows
  if (categories.some((c) => c.categoryId === manifest.categoryId && c.code === manifest.prefix))
    await admin('/workflow/category/' + manifest.categoryId, 'DELETE')
  for (const u of manifest.users) {
    const find = async () =>
      (await admin('/system/user/list?userName=' + u.userName)).rows.some(
        (r) => r.userId === u.userId && r.userName === u.userName
      )
    assert.ok(u.userName.startsWith(manifest.prefix))
    if (await find()) await admin('/system/user/' + u.userId, 'DELETE')
    assert.ok(!(await find()))
  }
  manifest.cleaned = true
  writeFileSync(manifestPath, JSON.stringify(manifest, null, 2))
}

export async function login(base, username, password) {
  assert.ok(username && password, 'Local login credential required')
  assert.equal(new URL(base).hostname, '127.0.0.1')
  let token
  async function api(path, method = 'GET', body) {
    const response = await fetch(base + '/prod-api' + path, {
      method,
      redirect: 'error',
      headers: {
        'Content-Type': 'application/json',
        Connection: 'close',
        ...(token ? { Authorization: 'Bearer ' + token } : {}),
      },
      ...(body ? { body: JSON.stringify(body) } : {}),
    })
    assert.equal(response.status, 200, path)
    const data = await response.json()
    assert.equal(data.code ?? 200, 200, path + ' rejected')
    return data
  }
  token = (await api('/login', 'POST', { username, password })).token
  assert.ok(token)
  return api
}
