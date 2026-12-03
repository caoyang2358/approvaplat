import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { execFileSync } from 'node:child_process'
import { bpmn } from '../ruoyi-ui/tests/e2e/fixtures/draft-bpmn.js'
import { cleanupFixture, login } from './assistant-fixtures.mjs'

const local = resolve('.local/assistant-demo')
const manifestPath = resolve(local, 'manifest.json')
const policyPath = resolve(local, 'policy.json')
const credentialPath = resolve(local, 'employee.credential.xml')
const base = process.env.ASSISTANT_DEMO_BASE_URL || 'http://127.0.0.1:11024'
const action = process.argv[2]

assert.ok(['create', 'cleanup'].includes(action), 'Usage: node bin/assistant-demo.mjs create|cleanup')
assert.equal(new URL(base).hostname, '127.0.0.1', 'Demo fixtures require the local platform')

const admin = await login(base, process.env.WORKFLOW_E2E_USERNAME, process.env.WORKFLOW_E2E_PASSWORD)
try {
  if (action === 'create') {
    assert.ok(!existsSync(manifestPath), 'A demo fixture manifest already exists')
    mkdirSync(local, { recursive: true })
    const prefix = 't2_' + randomUUID().replaceAll('-', '').slice(0, 14)
    const manifest = { prefix, users: [], models: [], categoryId: null }
    const save = () => writeFileSync(manifestPath, JSON.stringify(manifest, null, 2))
    writeFileSync(manifestPath, JSON.stringify(manifest), { flag: 'wx' })
    const roles = (await admin('/system/user/')).roles
    const starterRoles = roles.filter((role) => role.roleKey === 'workflow_starter')
    assert.equal(starterRoles.length, 1, 'Existing workflow starter role required')

    // SysLoginService checks both lengths even though the provisioning endpoint accepts longer values.
    const username = prefix + 'd'
    const password = randomBytes(12).toString('base64url') + 'Z9!a'
    await admin('/system/user', 'POST', {
      userName: username,
      nickName: '审批助手合成员工',
      password,
      roleIds: [starterRoles[0].roleId],
      status: '0',
    })
    const employees = (await admin('/system/user/list?userName=' + username)).rows.filter(
      (user) => user.userName === username
    )
    assert.equal(employees.length, 1)
    const employee = { userId: employees[0].userId, userName: username }
    manifest.users.push(employee)
    save()
    const signedIn = await login(base, username, password)
    try {
      assert.equal((await signedIn('/getInfo')).user.userId, employee.userId)
    } finally {
      await signedIn('/logout', 'POST')
    }

    await admin('/workflow/category', 'POST', { code: prefix, categoryName: '助手合成演示' })
    const categories = (await admin('/workflow/category/list?code=' + prefix)).rows.filter(
      (category) => category.code === prefix
    )
    assert.equal(categories.length, 1)
    manifest.categoryId = categories[0].categoryId
    save()

    const key = prefix + '_travel'
    const name = '合成审批演示流程'
    let xml = bpmn(key).replace('草稿整链回归', name)
    xml = xml
      .replace('value="PUBLIC"', 'value="USERS"')
      .replace(
        'name="approva.startScope.targetIds" value=""',
        'name="approva.startScope.targetIds" value="' + employee.userId + '"'
      )
    assert.ok(xml.includes('value="' + employee.userId + '"'), 'Synthetic workflow scope must be private')
    const model = (await admin('/workflow/model', 'POST', {
      modelKey: key,
      modelName: name,
      category: prefix,
      formType: 2,
    })).data
    const item = { key, modelId: model.modelId }
    manifest.models.push(item)
    save()
    const revision = (await admin('/workflow/model/' + item.modelId)).data.revision
    await admin('/workflow/model/save', 'POST', {
      modelId: item.modelId,
      expectedRevision: revision,
      bpmnXml: xml,
    })
    item.deploymentId = (await admin('/workflow/model/deploy?modelId=' + item.modelId, 'POST')).data.deploymentId
    save()

    writeFileSync(policyPath, JSON.stringify({
      mode: 'synthetic-demo',
      employeeId: employee.userId,
      deploymentIds: [item.deploymentId],
    }, null, 2))
    execFileSync('pwsh', ['-NoProfile', '-File', 'deploy/Save-AssistantDemoCredential.ps1', credentialPath], {
      input: JSON.stringify({ username, password }),
      stdio: ['pipe', 'inherit', 'inherit'],
    })
    console.log(JSON.stringify({
      username,
      employeeId: employee.userId,
      processKey: key,
      deploymentId: item.deploymentId,
      credentialPath,
    }))
  } else {
    assert.ok(existsSync(manifestPath), 'No assistant demo fixture manifest exists')
    await cleanupFixture(admin, manifestPath)
    const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
    const policy = existsSync(policyPath) ? JSON.parse(readFileSync(policyPath, 'utf8')) : null
    if (policy && policy.employeeId === manifest.users[0]?.userId &&
        policy.deploymentIds.every((id) => manifest.models.some((model) => model.deploymentId === id))) {
      unlinkSync(policyPath)
    }
    if (existsSync(credentialPath)) unlinkSync(credentialPath)
    unlinkSync(manifestPath)
    console.log('Assistant demo employee, workflow, and local policy were removed by their recorded IDs.')
  }
  await admin('/logout', 'POST')
} catch (failure) {
  await admin('/logout', 'POST').catch(() => {})
  throw failure
}
