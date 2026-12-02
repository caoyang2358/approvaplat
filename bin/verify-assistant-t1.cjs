// Run against rebuilt Java and Python services with the two retained T0 employee fixtures.
const assert = require('node:assert/strict')
const { spawnSync } = require('node:child_process')
const { randomUUID } = require('node:crypto')
const { readFileSync, readdirSync, writeFileSync, existsSync, mkdirSync, unlinkSync } = require('node:fs')
const { join, resolve } = require('node:path')
const { createRequire } = require('node:module')
const https = require('node:https')
const http = require('node:http')
const fromUi = createRequire(resolve(__dirname, '../ruoyi-ui/package.json'))
const { chromium } = fromUi('@playwright/test')

const root = resolve(__dirname, '..')
const baseURL = process.env.WORKFLOW_E2E_BASE_URL || 'http://127.0.0.1:11024'
const apiPrefix = '/prod-api'
const localRoot = join(root, '.local/assistant-t1')
const tlsRoot = join(localRoot, 'tls')
const gateDir = join(localRoot, 'gates')
const tracePath = join(localRoot, 'mcp-trace.jsonl')
const reportPath = join(localRoot, 't1-e2e.json')
const t0 = JSON.parse(readFileSync(join(root,
  'docs/verification/travel-expense-assistant/t0-workbench.json'), 'utf8'))
const fixtures = JSON.parse(readFileSync(join(root, '.local/t0-fixtures.json'), 'utf8'))
const secrets = JSON.parse(readFileSync(join(tlsRoot, 'secrets.json'), 'utf8'))

function mysql(sql) {
  const result = spawnSync('docker', [
    'compose', 'exec', '-T', 'mysql', 'sh', '-lc',
    'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --batch --skip-column-names -uroot "$MYSQL_DATABASE"'
  ], { cwd: root, input: sql + '\n', encoding: 'utf8', timeout: 15000 })
  assert.equal(result.status, 0,
    `approved database query failed: ${(result.stderr || '').trim()}`)
  return result.stdout.trim()
}

function captureBusinessCounts() {
  const value = mysql(`SELECT CONCAT(
    (SELECT COUNT(*) FROM ACT_HI_PROCINST), '|',
    (SELECT COUNT(*) FROM ACT_RU_EXECUTION), '|',
    (SELECT COUNT(*) FROM wf_process_draft), '|',
    (SELECT COUNT(*) FROM wf_attachment_upload))`)
  return value.split('|').map(Number)
}

function captureSessionPrimaryKey() {
  return mysql(`SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index)
    FROM information_schema.statistics
    WHERE table_schema=DATABASE() AND table_name='wf_assistant_session' AND index_name='PRIMARY'`)
}

function pairKey(item) {
  return `${item.definitionId}\u0000${item.deploymentId}`
}

function sortPairs(items) {
  return items.map(item => ({
    definitionId: item.definitionId,
    deploymentId: item.deploymentId
  })).sort((left, right) => pairKey(left).localeCompare(pairKey(right)))
}

function expectedPairs(label) {
  const employee = t0.employees.find(item => item.employee === label)
  return sortPairs(employee.deployments.filter(item => item.selectionFields === 0))
}

async function browserLogin(browser, label) {
  const context = await browser.newContext({ baseURL })
  const page = await context.newPage()
  const responses = []
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith(apiPrefix + '/workflow/')
        && request.method() !== 'GET') responses.push(request.method())
  })
  const [captchaResponse] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === apiPrefix + '/captchaImage'),
    page.goto('/login?redirect=/index')
  ])
  const captcha = await captchaResponse.json()
  assert.equal(captcha.code, 200)
  assert.equal(captcha.captchaEnabled, false, 'temporary CAPTCHA setting is not active')
  await page.getByPlaceholder('账号', { exact: true }).fill(process.env[`T0_${label}_USER`])
  await page.getByPlaceholder('密码', { exact: true }).fill(process.env[`T0_${label}_PASSWORD`])
  const [loginResponse] = await Promise.all([
    page.waitForResponse(response => new URL(response.url()).pathname === apiPrefix + '/login'
      && response.request().method() === 'POST'),
    page.locator('button.login-button').click()
  ])
  const loginBody = await loginResponse.json()
  assert.equal(loginBody.code, 200, `${label} login failed`)
  await page.waitForFunction(() => document.cookie.split('; ').some(item => item.startsWith('Admin-Token=')))
  const token = await page.evaluate(() => {
    const item = document.cookie.split('; ').find(value => value.startsWith('Admin-Token='))
    return decodeURIComponent(item.slice('Admin-Token='.length))
  })
  const info = await api(page, '/getInfo', 'GET', undefined, token)
  assert.equal(info.status, 200)
  assert.equal(info.body.user.userName, process.env[`T0_${label}_USER`])
  assert.ok(!info.body.roles.includes('admin') && !info.body.permissions.includes('*:*:*'))
  return { label, context, page, token, info: info.body, workflowWrites: responses }
}

async function api(page, path, method = 'GET', body, token, extraHeaders = {}) {
  return page.evaluate(async ({ path, method, body, token, extraHeaders }) => {
    const cookie = document.cookie.split('; ').find(value => value.startsWith('Admin-Token='))
    const current = token || (cookie && decodeURIComponent(cookie.slice('Admin-Token='.length)))
    const headers = { ...extraHeaders }
    if (current) headers.Authorization = 'Bearer ' + current
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    const response = await fetch('/prod-api' + path, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      redirect: 'error'
    })
    const text = await response.text()
    let value
    try { value = JSON.parse(text) } catch { value = { text } }
    return { status: response.status, body: value }
  }, { path, method, body, token, extraHeaders })
}

function localApi(path, method, body, token, extraHeaders = {}) {
  const url = new URL(apiPrefix + path, baseURL)
  return new Promise((resolveRequest, rejectRequest) => {
    const headers = { ...extraHeaders }
    if (token) headers.Authorization = 'Bearer ' + token
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    const request = http.request({ hostname: url.hostname, port: url.port,
      path: url.pathname + url.search, method, headers }, response => {
      const chunks = []
      response.on('data', chunk => chunks.push(chunk))
      response.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8')
        let value
        try { value = JSON.parse(text) } catch { value = { text } }
        resolveRequest({ status: response.statusCode, body: value })
      })
    })
    request.on('error', rejectRequest)
    request.end(body === undefined ? undefined : JSON.stringify(body))
  })
}

function employeeRequest(employee, path, method, body, extraHeaders) {
  return employee.page
    ? api(employee.page, path, method, body, employee.token, extraHeaders)
    : localApi(path, method, body, employee.token, extraHeaders)
}

async function createSession(employee) {
  const result = await employeeRequest(employee, '/assistant/sessions', 'POST', {},
    { 'X-Approva-Event-Ref': 'forged-browser-reference', 'X-Forwarded-For': '203.0.113.25' })
  assert.equal(result.status, 200, 'trusted employee session creation failed')
  assert.match(result.body.sessionId, /^[0-9a-f-]{36}$/)
  return result.body.sessionId
}

function waitForDiscovery(sessionId, ignoredEvents = new Set(), timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  return new Promise((resolveDiscovery, reject) => {
    const inspect = () => {
      const files = readdirSync(gateDir).filter(name => name.startsWith('discovered-') && name.endsWith('.json'))
      for (const name of files) {
        const marker = JSON.parse(readFileSync(join(gateDir, name), 'utf8'))
        if (marker.sessionId === sessionId && !ignoredEvents.has(marker.eventId)) {
          return resolveDiscovery(marker)
        }
      }
      if (Date.now() >= deadline) return reject(new Error('MCP discovery did not reach the real Java server'))
      setTimeout(inspect, 50)
    }
    inspect()
  })
}

function waitForAuthorization(sessionId, ignoredEvents = new Set(), timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  return new Promise((resolveAuthorization, reject) => {
    const inspect = () => {
      const trace = readFileSync(tracePath, 'utf8').trim().split(/\r?\n/).filter(Boolean)
        .map(line => JSON.parse(line))
      const denied = trace.find(item => item.kind === 'transport'
        && item.method === 'employee-context' && item.sessionId === sessionId
        && !ignoredEvents.has(item.eventId) && !item.success)
      if (denied) {
        return reject(new Error(`Java employee context returned HTTP ${denied.status}`))
      }
      const files = readdirSync(gateDir).filter(name => name.startsWith('authorized-') && name.endsWith('.json'))
      for (const name of files) {
        const marker = JSON.parse(readFileSync(join(gateDir, name), 'utf8'))
        if (marker.sessionId === sessionId && !ignoredEvents.has(marker.eventId)) {
          return resolveAuthorization(marker)
        }
      }
      if (Date.now() >= deadline) return reject(new Error('Java did not authorize the real employee event'))
      setTimeout(inspect, 50)
    }
    inspect()
  })
}

function waitForContextPending(sessionId, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  return new Promise((resolvePending, reject) => {
    const inspect = () => {
      const files = readdirSync(gateDir).filter(name => name.startsWith('context-pending-')
        && name.endsWith('.json'))
      for (const name of files) {
        const marker = JSON.parse(readFileSync(join(gateDir, name), 'utf8'))
        if (marker.sessionId === sessionId) return resolvePending(marker)
      }
      if (Date.now() >= deadline) return reject(new Error('employee context did not reach the identity gate'))
      setTimeout(inspect, 50)
    }
    inspect()
  })
}

function waitForFile(path, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs
  return new Promise((resolveFile, reject) => {
    const inspect = () => {
      if (existsSync(path)) return resolveFile()
      if (Date.now() >= deadline) return reject(new Error('identity fault result was not recorded'))
      setTimeout(inspect, 50)
    }
    inspect()
  })
}

async function releaseAfterDiscovery(employee, sessionId, options = {}) {
  const inputId = options.inputId || randomUUID()
  const ignoredEvents = new Set()
  for (const name of readdirSync(gateDir)) {
    if (!name.startsWith('authorized-') && !name.startsWith('discovered-')
        && !name.startsWith('context-pending-')) continue
    const marker = JSON.parse(readFileSync(join(gateDir, name), 'utf8'))
    if (marker.sessionId === sessionId) ignoredEvents.add(marker.eventId)
  }
  const request = employeeRequest(employee,
    `/assistant/sessions/${sessionId}/startable-processes`, 'POST', { inputId },
    { 'X-Approva-Event-Ref': randomUUID(), 'X-Approva-Session': randomUUID(),
      'X-Approva-Service-Key': 'forged-browser-key' })
  const authorized = await waitForAuthorization(sessionId, ignoredEvents)
  writeFileSync(join(gateDir, `release-authorized-${authorized.eventId}`), 'released')
  const marker = await waitForDiscovery(sessionId, ignoredEvents)
  const expiryBefore = mysql(`SELECT DATE_FORMAT(expires_at, '%Y-%m-%d %H:%i:%s.%f')
    FROM wf_assistant_event WHERE event_id='${marker.eventId}' AND session_id='${sessionId}'`)
  let mapping
  let ttlBefore
  let ttlAfter
  try {
    if (options.revokePermission) {
      mapping = findStartListMapping(employee.info.user.userId)
      ttlBefore = readRedisTtl(employee.token)
      removeStartListMapping(mapping)
    }
    if (options.logout) {
      const result = await api(employee.page, '/logout', 'POST', {}, employee.token)
      assert.equal(result.status, 200, 'employee logout did not revoke the original login')
    }
    if (options.expire) {
      mysql(`UPDATE wf_assistant_event SET expires_at=CURRENT_TIMESTAMP(6) - INTERVAL 1 SECOND
        WHERE event_id='${marker.eventId}' AND session_id='${sessionId}'`)
    }
    writeFileSync(join(gateDir, `release-${marker.eventId}`), 'released')
    const result = await request
    if (options.revokePermission) {
      ttlAfter = readRedisTtl(employee.token)
      assert.ok(ttlBefore >= ttlAfter, 'read-only identity verification renewed the login TTL')
    }
    return { ...result, marker, inputId, expiryBefore, ttlBefore, ttlAfter }
  } finally {
    if (existsSync(join(gateDir, `discovered-${marker.eventId}.json`))) {
      writeFileSync(join(gateDir, `release-${marker.eventId}`), 'released')
    }
    if (mapping) restoreStartListMapping(mapping)
  }
}

function findStartListMapping(userId) {
  const rows = mysql(`SELECT CONCAT(rm.role_id, ':', rm.menu_id)
    FROM sys_user_role ur
    JOIN sys_role_menu rm ON rm.role_id = ur.role_id
    JOIN sys_menu m ON m.menu_id = rm.menu_id
    WHERE ur.user_id = ${Number(userId)} AND m.perms = 'workflow:process:startList'
    ORDER BY rm.role_id`)
  const mappings = rows.split(/\r?\n/).filter(Boolean).map(row => {
    assert.match(row, /^\d+:\d+$/, 'A has an invalid start-list permission mapping')
    const [roleId, menuId] = row.split(':').map(Number)
    return { roleId, menuId }
  })
  assert.ok(mappings.length, 'A has no direct start-list permission mapping to revoke')
  return mappings
}

function removeStartListMapping(mapping) {
  for (const item of mapping) {
    mysql(`DELETE FROM sys_role_menu WHERE role_id=${item.roleId} AND menu_id=${item.menuId}`)
  }
  const remains = mysql(`SELECT COUNT(*) FROM sys_user_role ur
    JOIN sys_role_menu rm ON rm.role_id=ur.role_id
    JOIN sys_menu m ON m.menu_id=rm.menu_id
    WHERE ur.user_id=${Number(fixtures.users.A)} AND m.perms='workflow:process:startList'`)
  assert.equal(remains, '0', 'A retains another route to start-list permission')
}

function restoreStartListMapping(mapping) {
  const values = mapping.map(item => `(${item.roleId}, ${item.menuId})`).join(',')
  mysql(`INSERT IGNORE INTO sys_role_menu(role_id, menu_id) VALUES ${values}`)
}

function readRedisTtl(token) {
  const ref = decodeJwt(token).login_user_key
  assert.match(ref, /^[0-9a-f-]{36}$/i)
  const result = spawnSync('docker', ['compose', 'exec', '-T', 'redis', 'redis-cli',
    'TTL', `login_tokens:${ref}`], { cwd: root, encoding: 'utf8', timeout: 10000 })
  assert.equal(result.status, 0, 'cannot read original-login TTL')
  return Number(result.stdout.trim())
}

function decodeJwt(token) {
  const payload = token.split('.')[1]
  return JSON.parse(Buffer.from(payload, 'base64url').toString('utf8'))
}

function secureRequest(port, path, headers, body) {
  const ca = readFileSync(join(tlsRoot, 'ca.pem'))
  return new Promise((resolveRequest, reject) => {
    const request = https.request({ hostname: '127.0.0.1', port, path, method: 'POST',
      ca, rejectUnauthorized: true, headers: { 'Content-Type': 'application/json', ...headers } }, response => {
      const chunks = []
      response.on('data', chunk => chunks.push(chunk))
      response.on('end', () => resolveRequest({
        status: response.statusCode,
        body: Buffer.concat(chunks).toString('utf8')
      }))
    })
    request.on('error', reject)
    request.end(JSON.stringify(body))
  })
}

async function testPrivateAuthentication(validEvent) {
  const body = { eventId: validEvent.eventId, sessionId: validEvent.sessionId }
  const baseHeaders = { 'X-Approva-Event-Ref': validEvent.eventId,
    'X-Approva-Session': validEvent.sessionId }
  const javaCases = [
    { headers: baseHeaders, status: 401 },
    { headers: { ...baseHeaders, 'X-Approva-Service-Key': secrets.deliveryServiceKey }, status: 401 },
    { headers: { ...baseHeaders, 'X-Approva-Service-Key': 'invalid-service-key' }, status: 401 },
    { headers: { ...baseHeaders, 'X-Approva-Service-Key': secrets.javaServiceKey, Origin: baseURL }, status: 401 },
    { headers: { ...baseHeaders, 'X-Approva-Service-Key': [secrets.javaServiceKey, 'duplicate'] }, status: 401 }
  ]
  for (const item of javaCases) {
    const result = await secureRequest(18443, '/internal/assistant/context', item.headers, body)
    assert.equal(result.status, item.status, 'Java private HTTPS authentication boundary failed')
  }
  const pythonCases = [
    {},
    { 'X-Approva-Service-Key': secrets.javaServiceKey },
    { 'X-Approva-Service-Key': [secrets.deliveryServiceKey, 'duplicate'] },
    { 'X-Approva-Service-Key': secrets.deliveryServiceKey, Origin: baseURL }
  ]
  for (const headers of pythonCases) {
    const result = await secureRequest(18444, '/internal/assistant/events', headers, {
      eventId: validEvent.eventId, sessionId: validEvent.sessionId,
      eventKind: 'list_startable_processes'
    })
    assert.equal(result.status, 401, 'Python private HTTPS authentication boundary failed')
  }
}

async function testPendingEventBinding(employee) {
  const sessionId = await createSession(employee)
  const ignoredEvents = new Set()
  for (const name of readdirSync(gateDir)) {
    if (!name.startsWith('authorized-') && !name.startsWith('discovered-')) continue
    const marker = JSON.parse(readFileSync(join(gateDir, name), 'utf8'))
    if (marker.sessionId === sessionId) ignoredEvents.add(marker.eventId)
  }
  const request = employeeRequest(employee,
    `/assistant/sessions/${sessionId}/startable-processes`, 'POST', { inputId: randomUUID() })
  const authorized = await waitForAuthorization(sessionId, ignoredEvents)
  writeFileSync(join(gateDir, `release-authorized-${authorized.eventId}`), 'released')
  const marker = await waitForDiscovery(sessionId, ignoredEvents)
  try {
    const mismatch = await secureRequest(18443, '/internal/assistant/context', {
      'X-Approva-Service-Key': secrets.javaServiceKey,
      'X-Approva-Event-Ref': marker.eventId,
      'X-Approva-Session': marker.sessionId
    }, { eventId: marker.eventId, sessionId: randomUUID() })
    assert.equal(mismatch.status, 403,
      'an active event accepted a request body bound to another Session')
  } finally {
    writeFileSync(join(gateDir, `release-${marker.eventId}`), 'released')
  }
  const result = await request
  assert.equal(result.status, 200, 'the valid event failed after the binding probe')
  assert.deepEqual(sortPairs(result.body.items), expectedPairs(employee.label))
  return marker
}

async function testIdentityDependencyFailure(employee) {
  const caller = { label: employee.label, token: employee.token }
  const sessionId = await createSession(caller)
  const outageGate = join(gateDir, 'identity-outage-enabled')
  writeFileSync(outageGate, 'enabled')
  const request = employeeRequest(caller,
    `/assistant/sessions/${sessionId}/startable-processes`, 'POST',
    { inputId: randomUUID() })
  let marker
  let redisStopped = false
  let result
  let redisReady = false
  try {
    marker = await waitForContextPending(sessionId)
    const stopped = spawnSync('docker', ['compose', 'stop', 'redis'], {
      cwd: root, encoding: 'utf8', timeout: 15000
    })
    assert.equal(stopped.status, 0, 'could not stop the isolated test Redis container')
    redisStopped = true
    writeFileSync(join(gateDir, `release-context-${marker.eventId}`), 'released')
    await waitForFile(join(gateDir, `context-denied-${marker.eventId}`))
    result = await request
  } finally {
    if (redisStopped) {
      const started = spawnSync('docker', ['compose', 'start', 'redis'], {
        cwd: root, encoding: 'utf8', timeout: 15000
      })
      assert.equal(started.status, 0, 'could not restart the test Redis container')
      const deadline = Date.now() + 15000
      let ready = false
      while (Date.now() < deadline) {
        const ping = spawnSync('docker', ['compose', 'exec', '-T', 'redis', 'redis-cli', 'ping'], {
          cwd: root, encoding: 'utf8', timeout: 5000
        })
        if (ping.status === 0 && ping.stdout.trim() === 'PONG') {
          ready = true
          break
        }
        await new Promise(resolveReady => setTimeout(resolveReady, 250))
      }
      assert.ok(ready, 'test Redis did not recover after the identity fault injection')
      redisReady = true
    }
    if (marker && !redisReady) {
      writeFileSync(join(gateDir, `release-context-${marker.eventId}`), 'released')
    }
    unlinkSync(outageGate)
    if (marker) unlinkSync(join(gateDir, `release-context-${marker.eventId}`))
  }
  assert.equal(result.status, 502, 'an unavailable employee identity service returned data')
  const trace = readFileSync(tracePath, 'utf8').trim().split(/\r?\n/).filter(Boolean)
    .map(line => JSON.parse(line))
  const identity = trace.find(item => item.kind === 'transport' && item.eventId === marker.eventId
    && item.method === 'employee-context')
  assert.equal(identity?.status, 503,
    'Java did not fail closed when Redis identity lookup was unavailable')
  return { marker, responseStatus: result.status, javaContextStatus: identity.status,
    redisRestoredAndPinged: redisReady }
}

async function testPublicProxy(page) {
  for (const path of [
    '/prod-api/internal/assistant/context',
    '/prod-api/internal/assistant/mcp',
    '/dev-api/internal/assistant/events',
    '/prod-api%2Finternal/assistant/mcp',
    '/prod-api/%69nternal/assistant/mcp'
  ]) {
    const response = await page.request.get(path, { maxRedirects: 0 })
    assert.equal(response.status(), 403, `web proxy exposed private route ${path}`)
  }
  const forwarded = await page.request.get('/prod-api/captchaImage', {
    headers: {
      'X-Approva-Service-Key': secrets.javaServiceKey,
      'X-Approva-Event-Ref': randomUUID(),
      'X-Forwarded-For': '203.0.113.25'
    }
  })
  assert.equal(forwarded.status(), 200, 'ordinary proxied request failed with forged private headers')
}

async function main() {
  for (const name of ['T0_A_USER', 'T0_A_PASSWORD', 'T0_B_USER', 'T0_B_PASSWORD']) {
    assert.ok(process.env[name], `${name} must be loaded into the test process`)
  }
  assert.notEqual(process.env.T0_A_USER, process.env.T0_B_USER)
  if (!existsSync(gateDir)) mkdirSync(gateDir, { recursive: true })
  for (const name of readdirSync(gateDir)) {
    if (/^(authorized|discovered|release(?:-authorized)?|context-pending|context-denied)-/.test(name)
        || name === 'identity-outage-enabled') {
      unlinkSync(join(gateDir, name))
    }
  }
  writeFileSync(tracePath, '')
  const businessCountsBefore = captureBusinessCounts()
  const sessionPrimaryKey = captureSessionPrimaryKey()
  assert.equal(sessionPrimaryKey, 'session_id', 'approval Session is not keyed solely by sessionId')
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge', headless: true })
  let a
  let b
  let revoked
  let loginExpired
  let resumed
  let permissionMapping
  try {
    [a, b] = await Promise.all([browserLogin(browser, 'A'), browserLogin(browser, 'B')])
    assert.notDeepEqual(a.info.roles.sort(), b.info.roles.sort())
    assert.notEqual(a.info.user.userId, b.info.user.userId)

    const [aSession, bSession] = await Promise.all([createSession(a), createSession(b)])
    assert.notEqual(aSession, bSession, 'concurrent employee sessions share an identifier')
    assert.equal(mysql(`SELECT owner_id FROM wf_assistant_session WHERE session_id='${aSession}'`),
      String(a.info.user.userId), 'A Session was not bound to A\'s employee identity')
    assert.equal(mysql(`SELECT owner_id FROM wf_assistant_session WHERE session_id='${bSession}'`),
      String(b.info.user.userId), 'B Session was not bound to B\'s employee identity')
    const crossOwner = await api(b.page, `/assistant/sessions/${aSession}/startable-processes`,
      'POST', { inputId: randomUUID() }, b.token)
    assert.equal(crossOwner.status, 403, 'B read A\'s assistant Session')
    const [aRead, bRead] = await Promise.all([
      releaseAfterDiscovery(a, aSession),
      releaseAfterDiscovery(b, bSession)
    ])
    assert.equal(aRead.status, 200)
    assert.deepEqual(sortPairs(aRead.body.items), expectedPairs('A'), 'A T0 deployment pairs differ')
    assert.equal(aRead.body.total, expectedPairs('A').length)
    assert.equal(bRead.status, 200)
    assert.deepEqual(sortPairs(bRead.body.items), expectedPairs('B'), 'B T0 deployment pairs differ')
    assert.equal(bRead.body.total, expectedPairs('B').length)
    const firstValidEvent = aRead.marker

    const duplicate = await api(a.page,
      `/assistant/sessions/${aSession}/startable-processes`, 'POST',
      { inputId: aRead.inputId }, a.token)
    assert.equal(duplicate.status, 403, 'a closed input was delivered again')
    const duplicateState = mysql(`SELECT CONCAT(COUNT(*), '|', MIN(event_id), '|',
      MIN(DATE_FORMAT(expires_at, '%Y-%m-%d %H:%i:%s.%f')), '|',
      MIN(IF(closed_at IS NULL, 'open', 'closed')))
      FROM wf_assistant_event WHERE session_id='${aSession}' AND input_id='${aRead.inputId}'`)
    const originalState = mysql(`SELECT CONCAT(COUNT(*), '|', MIN(event_id), '|',
      MIN(DATE_FORMAT(expires_at, '%Y-%m-%d %H:%i:%s.%f')), '|',
      MIN(IF(closed_at IS NULL, 'open', 'closed')))
      FROM wf_assistant_event WHERE event_id='${aRead.marker.eventId}'`)
    assert.equal(duplicateState, originalState, 'duplicate event changed its ID, cutoff, or terminal state')

    const concurrent = await Promise.all([a, a].map(async employee => {
      const sessionId = await createSession(employee)
      const result = await releaseAfterDiscovery(employee, sessionId)
      assert.equal(result.status, 200)
      assert.deepEqual(sortPairs(result.body.items), expectedPairs('A'))
      return result.marker
    }))
    const concurrentBSession = await createSession(b)
    const concurrentB = await releaseAfterDiscovery(b, concurrentBSession)
    assert.equal(concurrentB.status, 200)
    assert.deepEqual(sortPairs(concurrentB.body.items), expectedPairs('B'))

    const revokedSession = await createSession(a)
    revoked = await releaseAfterDiscovery(a, revokedSession, { revokePermission: true })
    assert.equal(revoked.status, 502, 'Java did not deny the MCP call after live permission revocation')

    const logoutSession = await createSession(a)
    loginExpired = await releaseAfterDiscovery(a, logoutSession, { logout: true })
    assert.equal(loginExpired.status, 502, 'Java continued an MCP call after the original login was removed')
    const staleAttempt = await api(a.page,
      `/assistant/sessions/${logoutSession}/startable-processes`, 'POST',
      { inputId: randomUUID() }, a.token)
    assert.equal(staleAttempt.body.code, 401, 'the logged-out employee login remained usable')

    const freshA = await browserLogin(browser, 'A')
    resumed = await releaseAfterDiscovery(freshA, logoutSession)
    assert.equal(resumed.status, 200, 'a new valid login could not resume the owned approval session')
    assert.deepEqual(sortPairs(resumed.body.items), expectedPairs('A'))

    const expiredSession = await createSession(freshA)
    const expired = await releaseAfterDiscovery(freshA, expiredSession, { expire: true })
    assert.equal(expired.status, 502, 'expired employee event did not fail closed')
    const expiredState = mysql(`SELECT CONCAT(COUNT(*), '|', MIN(input_id), '|',
      MIN(DATE_FORMAT(expires_at, '%Y-%m-%d %H:%i:%s.%f')), '|',
      MIN(IF(closed_at IS NULL, 'open', 'closed')))
      FROM wf_assistant_event WHERE event_id='${expired.marker.eventId}' AND session_id='${expiredSession}'`)
    assert.equal(expiredState.split('|')[0], '1')
    assert.equal(expiredState.split('|')[1], expired.inputId)
    assert.equal(expiredState.split('|')[3], 'closed', 'expired event was not closed by its terminal report')
    assert.notEqual(expired.expiryBefore, expiredState.split('|')[2], 'event cutoff was not enforced')

    await testPrivateAuthentication(firstValidEvent)
    const boundEvent = await testPendingEventBinding(freshA)
    const identityDependency = await testIdentityDependencyFailure(freshA)
    await testPublicProxy(freshA.page)
    const trace = readFileSync(tracePath, 'utf8').trim().split(/\r?\n/).filter(Boolean)
      .map(line => JSON.parse(line))
    const grouped = {}
    for (const item of trace) {
      const current = grouped[item.eventId] || (grouped[item.eventId] = {
        sessionId: item.sessionId, methods: {}, outcomes: {}, tools: {}
      })
      assert.equal(current.sessionId, item.sessionId, 'one Run crossed Java Session identities')
      if (item.kind === 'transport') {
        current.methods[item.method] = (current.methods[item.method] || 0) + 1
        current.transportStatuses ||= {}
        current.transportStatuses[item.method] ||= []
        current.transportStatuses[item.method].push(item.status)
        if (item.toolName) current.tools[item.toolName] = (current.tools[item.toolName] || 0) + 1
      } else {
        current.outcomes[item.method] = (current.outcomes[item.method] || 0) + Number(item.success)
        if (item.toolNames.length) current.discoveredTools = item.toolNames
      }
    }
    const markers = [aRead.marker, bRead.marker, ...concurrent, concurrentB.marker,
      revoked.marker, loginExpired.marker, resumed.marker, expired.marker,
      boundEvent, identityDependency.marker]
    assert.equal(new Set(markers.map(item => item.eventId)).size, markers.length,
      'concurrent employee Runs reused an event identifier')
    for (const marker of markers.filter(item => item.eventId !== expired.marker.eventId
        && item.eventId !== identityDependency.marker.eventId)) {
      assert.equal(grouped[marker.eventId].sessionId, marker.sessionId)
      assert.equal(grouped[marker.eventId].methods['tools/list'], 1)
      assert.deepEqual(grouped[marker.eventId].discoveredTools, ['list_startable_processes'])
      assert.equal(grouped[marker.eventId].methods['initialize'], 1)
      assert.equal(grouped[marker.eventId].methods['notifications/initialized'], 1)
    }
    assert.equal(grouped[aRead.marker.eventId].tools.list_startable_processes, 1)
    assert.equal(grouped[bRead.marker.eventId].tools.list_startable_processes, 1)
    assert.equal(grouped[revoked.marker.eventId].methods['tools/call'], 1)
    assert.equal(grouped[loginExpired.marker.eventId].methods['tools/call'], 1)
    assert.equal(grouped[resumed.marker.eventId].methods['tools/call'], 1)
    assert.equal(grouped[expired.marker.eventId].methods.initialize, 1)
    assert.equal(grouped[expired.marker.eventId].outcomes.initialize, 1)
    assert.equal(grouped[expired.marker.eventId].methods['tools/list'], 1)
    assert.equal(grouped[expired.marker.eventId].methods['tools/call'], 1)
    // A rejected MCP request can fail at the Java transport boundary before
    // the Python SDK produces a ClientSession outcome record.  The transport
    // status above is the authoritative evidence for this fail-closed case.
    assert.equal(grouped[expired.marker.eventId].outcomes['tools/call'] || 0, 0)
    assert.deepEqual(grouped[expired.marker.eventId].transportStatuses['tools/call'], [403])
    assert.equal(grouped[identityDependency.marker.eventId].methods['employee-context'], 1)
    assert.deepEqual(grouped[identityDependency.marker.eventId].transportStatuses['employee-context'], [503])
    assert.equal(grouped[identityDependency.marker.eventId].methods['tools/list'] || 0, 0)

    const businessCountsAfter = captureBusinessCounts()
    assert.deepEqual(businessCountsAfter, businessCountsBefore,
      'read-only T1 changed process instances, executions, drafts, or attachments')
    for (const employee of [a, b, freshA]) {
      assert.deepEqual(employee.workflowWrites, [], 'T1 emitted a workflow write request')
      await employee.context.close()
    }

    const evidence = {
      environment: {
        web: baseURL,
        javaPrivateHttps: 'https://127.0.0.1:18443',
        pythonPrivateHttps: 'https://127.0.0.1:18444',
        rebuiltJarSha256: process.env.T1_JAR_SHA256,
        employees: [
          { label: 'A', userId: a.info.user.userId, allowedDeploymentPairs: expectedPairs('A').length },
          { label: 'B', userId: b.info.user.userId, allowedDeploymentPairs: expectedPairs('B').length }
        ]
      },
      t0PairComparison: {
        A: { expected: expectedPairs('A'), actual: sortPairs(aRead.body.items) },
        B: { expected: expectedPairs('B'), actual: sortPairs(bRead.body.items) }
      },
      mcpRequests: grouped,
      revocationBetweenDiscoveryAndCall: {
        permissionRemovedAfterToolsList: true,
        responseStatus: revoked.status,
        javaCallCount: grouped[revoked.marker.eventId].methods['tools/call'],
        loginTtlBeforeSeconds: revoked.ttlBefore,
        loginTtlAfterSeconds: revoked.ttlAfter
      },
      originalLoginInvalidation: {
        loggedOutAfterToolsList: true,
        responseStatus: loginExpired.status,
      staleEmployeeRequestHttpStatus: staleAttempt.status,
      staleEmployeeRequestApplicationCode: staleAttempt.body.code,
        renewedLoginCanReuseSession: resumed.status === 200
      },
      eventLifecycle: {
        sessionPrimaryKey,
        duplicateClosedInputStatus: duplicate.status,
        duplicateInputState: duplicateState,
        expiredEvent: expiredState,
        expiredEventMcpMethods: grouped[expired.marker.eventId].methods
      },
      privateAuthentication: 'passed',
      activeEventSessionBinding: {
        eventId: boundEvent.eventId,
        sessionId: boundEvent.sessionId,
        mismatchedBodyStatus: 403
      },
      identityDependencyFailure: {
        redisStoppedAfterDiscovery: true,
        responseStatus: identityDependency.responseStatus,
        javaContextStatus: identityDependency.javaContextStatus,
        redisRestoredAndPinged: identityDependency.redisRestoredAndPinged
      },
      publicProxyIsolation: 'passed',
      businessWriteCounts: { before: businessCountsBefore, after: businessCountsAfter }
    }
    writeFileSync(reportPath, JSON.stringify(evidence, null, 2))
    process.stdout.write(JSON.stringify(evidence, null, 2) + '\n')
  } finally {
    if (permissionMapping) restoreStartListMapping(permissionMapping)
    for (const employee of [a, b].filter(Boolean)) await employee.context.close()
    await browser.close()
  }
}

main().catch(error => {
  console.error(error.stack || error.message)
  process.exitCode = 1
})
