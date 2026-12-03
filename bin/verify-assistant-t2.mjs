import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { randomUUID } from 'node:crypto'
import { createRequire } from 'node:module'
import { existsSync, mkdirSync, readdirSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { withEmployees, login, cleanupFixture } from './assistant-fixtures.mjs'

const base = process.env.WORKFLOW_E2E_BASE_URL
const registration = JSON.parse(
  readFileSync(process.env.WORKFLOW_VERIFICATION_STATE_PATH, 'utf8').replace(/^\uFEFF/, '')
)
assert.equal(registration.status, 'active')
assert.equal(registration.serverUuid, '1e14f985-e282-11f1-8c03-ee176c713462')
assert.equal(process.env.WORKFLOW_DEVELOPMENT_TEST_OPT_IN, 'approvaplat:' + registration.runId)
const { chromium, expect } = createRequire(new URL('../ruoyi-ui/package.json', import.meta.url))(
  '@playwright/test'
)
const evidence = []
const runId = randomUUID()
const delay = (ms) => new Promise((done) => setTimeout(done, ms))
async function until(check) {
  const end = Date.now() + 100_000
  while (Date.now() < end) {
    const value = await check()
    if (value) return value
    await delay(150)
  }
  throw Error('Timed out waiting for observable T2 event')
}
function sql(text) {
  return execFileSync(
    'docker',
    [
      'compose',
      'exec',
      '-T',
      'mysql',
      'sh',
      '-lc',
      'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --batch --skip-column-names -uroot "$MYSQL_DATABASE"',
    ],
    { input: text, encoding: 'utf8', timeout: 15000 }
  ).trim()
}
assert.equal(sql("SELECT CONCAT(@@server_uuid,'|',DATABASE())"), registration.serverUuid + '|approvaplat')
const counts = () =>
  sql(
    'SELECT (SELECT COUNT(*) FROM ACT_HI_PROCINST),(SELECT COUNT(*) FROM ACT_RU_EXECUTION),' +
      '(SELECT COUNT(*) FROM wf_process_draft),(SELECT COUNT(*) FROM wf_attachment_upload)'
  )
    .split(/\s+/)
    .map(Number)

function redisWrites() {
  const redis = (...args) =>
    execFileSync('docker', ['compose', 'exec', '-T', 'redis', 'redis-cli', '--json', ...args], {
      encoding: 'utf8',
    })
  const commands = JSON.parse(redis('COMMAND'))
  const writes = new Set(
    commands.filter((command) => command[2].includes('write')).map((command) => command[0])
  )
  const info = redis('INFO', 'commandstats')
  return Object.fromEntries(
    [...info.matchAll(/^cmdstat_([^:]+):calls=(\d+)/gm)]
      .filter(([, name]) => writes.has(name))
      .map(([, name, n]) => [name, Number(n)])
  )
}

// Reduce command names and key families in memory. Redis arguments never enter evidence or console.
async function observeRecoveryRedis(action) {
  const container = execFileSync('docker', ['compose', 'ps', '-q', 'redis'], { encoding: 'utf8' }).trim()
  assert.match(container, /^[a-f0-9]{12,64}$/)
  const child = spawn('docker', ['exec', '-i', container, 'redis-cli', '--raw'], {
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  })
  const rows = createInterface({ input: child.stdout })
  const it = rows[Symbol.asyncIterator]()
  child.stdin.write('CLIENT ID\n')
  const clientId = (await it.next()).value
  assert.match(clientId, /^[0-9]+$/)
  child.stdin.write('MONITOR\n')
  assert.equal((await it.next()).value, 'OK')
  const counts = { loginWrites: 0, delegationWrites: 0, cacheWrites: 0, unclassifiedWrites: 0, reads: 0 }
  const writes = new Set(
    JSON.parse(
      execFileSync('docker', ['compose', 'exec', '-T', 'redis', 'redis-cli', '--json', 'COMMAND'], {
        encoding: 'utf8',
      })
    )
      .filter((c) => c[2].includes('write'))
      .map((c) => c[0])
  )
  const consume = (async () => {
    for await (const line of it) {
      const match = /\] "([^"]+)"(?: "([^"]*)")?/.exec(line)
      if (!match) continue
      const command = match[1].toLowerCase(),
        key = match[2] ?? ''
      if (!writes.has(command)) {
        counts.reads++
        continue
      }
      if (key.startsWith('login_tokens:')) counts.loginWrites++
      else if (/assistant|delegat|approva/i.test(key)) counts.delegationWrites++
      else if (/^(sys_config:|sys_dict:)/.test(key)) counts.cacheWrites++
      else counts.unclassifiedWrites++
    }
  })()
  try {
    await action()
  } finally {
    await delay(300)
    execFileSync('docker', ['exec', container, 'redis-cli', 'CLIENT', 'KILL', 'ID', clientId], {
      stdio: 'ignore',
    })
    rows.close()
    child.stdin.end()
    child.kill()
    child.stdout.destroy()
    child.stderr.destroy()
    await consume
  }
  assert.equal(counts.loginWrites + counts.delegationWrites + counts.unclassifiedWrites, 0)
  assert.ok(counts.reads > 0)
  return counts
}

async function verify(employees, sample, admin, round) {
  const checkpoints = resolve('.local/assistant-t1', sample.prefix + '.sqlite')
  function head(session) {
    return JSON.parse(
      execFileSync(
        resolve('.local/t1-venv/Scripts/python.exe'),
        ['-m', 'assistant.tests.read_thread_evidence', checkpoints, session],
        { encoding: 'utf8', env: { ...process.env, PYTHONUTF8: '1' } }
      )
    )
  }
  let uiSession
  const gate = resolve('.local/assistant-t1', sample.prefix + '-gates')
  mkdirSync(gate)
  const env = {
    ...process.env,
    ASSISTANT_SAMPLE_PREFIX: sample.prefix,
    ASSISTANT_T2_GATE_DIR: gate,
    ASSISTANT_CHECKPOINT_FILE: checkpoints,
    ASSISTANT_MODEL_EMPLOYEES: employees.map((u) => u.userId).join(','),
    ASSISTANT_MODEL_DEPLOYMENTS: sample.models.map((m) => m.deploymentId).join(','),
  }
  for (const u of employees) {
    env['T0_' + u.label + '_USER'] = u.userName
    env['T0_' + u.label + '_PASSWORD'] = u.password
  }
  execFileSync('pwsh', ['-NoProfile', '-File', 'deploy/Stop-Assistant-T1.ps1'], { stdio: 'inherit' })
  delete env.WORKFLOW_VERIFICATION_STATE_PATH
  execFileSync(
    'pwsh',
    ['-NoProfile', '-File', 'deploy/Start-Assistant-T1.ps1', '-Conversation', '-AllowSyntheticModel'],
    { env, stdio: 'inherit' }
  )
  try {
    const before = counts()
    const baseline = JSON.parse(
      execFileSync(process.execPath, ['bin/observe-assistant-workbench.cjs'], { env, encoding: 'utf8' })
    )
    const selected = baseline.employees.find((e) => e.employee === 'A').selected
    assert.equal(selected.type, 'process_selected')
    execFileSync(
      resolve('.local/t1-venv/Scripts/python.exe'),
      [
        '-c',
        'import sys,json;from assistant.state import merge_messages;m={"role":"user","id":"observed-click","uiEvent":json.load(sys.stdin)};assert merge_messages([], [m])==[m]',
      ],
      { input: JSON.stringify(selected), env: { ...env, PYTHONUTF8: '1' } }
    )
    evidence.push({ originalWorkbenchSelection: selected, stateRoundTrip: true })
    const browser = await chromium.launch({ channel: env.PLAYWRIGHT_CHANNEL || 'msedge' })
    try {
      for (const user of employees) {
        const prior = redisWrites()
        const api = await login(base, user.userName, user.password)
        const logged = redisWrites()
        assert.ok((logged.set ?? 0) > (prior.set ?? 0), 'positive control: normal login writes observable')
        try {
          const { sessionId } = await api('/assistant/sessions', 'POST')
          const catalog = await api('/assistant/sessions/' + sessionId + '/startable-processes', 'POST', {
            inputId: randomUUID(),
          })
          assert.deepEqual(redisWrites(), logged, 'unexpected Redis write between login and read completion')
          const pairs = (rows) => rows.map((r) => JSON.stringify([r.definitionId, r.deploymentId])).sort()
          const original = baseline.employees
            .find((e) => e.employee === user.label)
            .deployments.filter((d) => d.selectionFields === 0)
          assert.deepEqual(pairs(catalog.items), pairs(original))
          if (user.label === 'A') {
            const target = sample.models.find((m) => m.key.endsWith('_expense'))
            assert.equal(
              catalog.items.find((r) => r.deploymentId === target.deploymentId)?.processName,
              '合成差旅报销'
            )
          }
          evidence.push({
            employee: user.label,
            pairs: pairs(original),
            verifiedDeployment: sample.models.map((m) => m.deploymentId),
            redisWriteCommandsDuringRead: 0,
            loginSetDelta: logged.set - (prior.set ?? 0),
          })
        } finally {
          await api('/logout', 'POST')
        }
      }
      const page = await browser.newPage({ baseURL: base })
      await page.goto('/login?redirect=/index')
      await page.getByPlaceholder('账号', { exact: true }).fill(employees[0].userName)
      await page.getByPlaceholder('密码', { exact: true }).fill(employees[0].password)
      await Promise.all([
        page.waitForURL((url) => url.pathname != '/login'),
        page.locator('button.login-button').click(),
      ])
      await page.getByRole('button', { name: '打开会话' }).click()
      await Promise.all([
        page.waitForResponse(
          (r) => r.request().method() === 'POST' && r.url().endsWith('/assistant/sessions')
        ),
        page.getByRole('button', { name: '新建会话' }).click(),
      ])
      const box = page.getByRole('textbox', { name: '给审批助手的消息' })
      const readTrace = () =>
        readFileSync(gate + '/reads.jsonl', 'utf8')
          .trim()
          .split('\n')
          .map(JSON.parse)
      const previousReads = readTrace().length
      for (const [i, msg] of [
        '我已经出差回来了，请按名称查询“合成差旅报销”，告诉我查询到的候选名称。',
        '刚才查询到的流程叫什么？只回顾上次的查询结果。',
      ].entries()) {
        await box.fill(msg)
        const [accepted] = await Promise.all([
          page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/messages')),
          page.getByRole('button', { name: '发送', exact: true }).click(),
        ])
        uiSession = (await accepted.json()).sessionId
        const item = page.locator('.conversation li').nth(i).locator('p').last()
        await expect(item).toContainText('合成差旅报销', { timeout: 185000 })
      }
      await page.reload()
      await page.getByRole('button', { name: '打开会话' }).click()
      await expect(page.locator('.conversation li')).toHaveCount(2)
      await expect(page.locator('.conversation li').last()).toContainText('合成差旅报销')
      const observed = readTrace().slice(previousReads)
      const expense = sample.models.find((m) => m.key.endsWith('_expense'))
      assert.ok(
        observed.some((call) => call.pairs.some(([, deployment]) => deployment === expense.deploymentId))
      )
      evidence.push({
        uiReadTrace: observed,
        uiResults: await page.locator('.conversation li p:last-child').allTextContents(),
      })
      const snap = head(uiSession)
      assert.equal(snap.threadId, uiSession)
      assert.equal(snap.state.messages.filter((m) => m.role === 'user').length, 2)
      const lastInput = snap.state.messages.findLastIndex((m) => m.role === 'user')
      assert.ok(!snap.state.messages.slice(lastInput).some((m) => m.toolCalls))
      evidence.push({ workbench: snap })
      const events = snap.state.messages.filter((m) => m.role === 'user')
      for (const [i, event] of events.entries()) {
        const requests = readFileSync(gate + '/projection-' + event.id, 'utf8')
          .trim()
          .split('\n')
          .map(JSON.parse)
        for (const request of requests) {
          assert.deepEqual(request.callIds, request.resultIds)
          assert.equal(request.roles.filter((r) => r === 'user').length, i + 1)
          assert.ok(request.toolNames.every((name) => name === 'list_startable_processes'))
        }
        evidence.push({ event: event.id, modelProjection: requests })
      }
      if (round === 1) {
        const question = '我要另外办一笔出差手续，这笔是行前申请还是返程报销我还没说明。请先问我，等我回答。'
        let lost
        const dropReply = async (route) => {
          if (route.request().method() !== 'POST') return route.continue()
          const accepted = await route.fetch()
          lost = await accepted.json()
          assert.ok(lost.eventId)
          await route.abort('connectionreset')
        }
        await page.route('**/messages', dropReply)
        const send = page.getByRole('button', { name: '发送', exact: true })
        await box.fill(question)
        await send.click()
        await expect(page.getByRole('status').filter({ hasText: '发送确认尚未收到' })).toBeVisible()
        await page.unroute('**/messages', dropReply)
        await page.reload()
        await page.getByRole('button', { name: '打开会话' }).click()
        const line = page.locator('.conversation li').nth(2).locator('p').last()
        await expect(line).toContainText(/申请|报销/, { timeout: 185000 })
        await box.fill(question)
        const retry = page.waitForResponse(
          (r) => r.request().method() === 'POST' && r.url().endsWith('/messages')
        )
        await send.click()
        assert.equal((await (await retry).json()).eventId, lost.eventId)
        const ended = head(uiSession)
        assert.deepEqual(ended.next, [])
        assert.equal(ended.state.messages.filter((m) => m.id === lost.eventId).length, 1)
        await box.fill('新的一笔也已经回来了，请按名称查询“合成差旅报销”。')
        await send.click()
        await expect(page.locator('.conversation li').nth(3).locator('p').last()).toContainText(
          '合成差旅报销',
          { timeout: 185000 }
        )
        const later = head(uiSession)
        const turns = later.state.messages.filter((m) => m.role === 'user')
        assert.equal(turns.length, 4)
        assert.notEqual(turns[3].id, lost.eventId)
        evidence.push({
          browserLostAcknowledgement: {
            event: lost.eventId,
            duplicateUserMessages: 0,
            clarificationEnded: true,
            followUpEvent: turns[3].id,
            threadId: uiSession,
          },
        })
      }
    } finally {
      await browser.close()
    }
    assert.deepEqual(counts(), before)
    evidence.push({ businessBefore: before, businessAfter: counts(), uiMessages: 2 })
    if (round === 1) {
      const user = employees[0],
        api = await login(base, user.userName, user.password)
      const b = await login(base, employees[1].userName, employees[1].password)
      const { sessionId } = await api('/assistant/sessions', 'POST')
      const path = '/assistant/sessions/' + sessionId + '/messages'
      try {
        await assert.rejects(() => b(path))
        const forged = randomUUID()
        await assert.rejects(() =>
          api(path, 'POST', {
            inputId: forged,
            content: '合成负对照',
            uiEvent: { type: 'process_selected', definitionId: 'fake', deploymentId: 'fake' },
          })
        )
        assert.ok(!(await api(path)).some((row) => row.inputId === forged))
        for (const component of ['java', 'assistant']) {
          const marker = gate + '/pause-after-model'
          writeFileSync(marker, '')
          try {
            const body = { inputId: randomUUID(), content: '合成测试：请直接回答“收到”，无需查询。' }
            const [one, two] = await Promise.all([api(path, 'POST', body), api(path, 'POST', body)])
            assert.equal(one.eventId, two.eventId)
            const id = one.eventId
            assert.match(id, /^[a-f0-9-]{36}$/)
            await until(() => existsSync(gate + '/model-returned-' + id))
            const binding = () =>
              sql(
                "SELECT CONCAT(session_id,'|',UNIX_TIMESTAMP(first_dispatch),'|',UNIX_TIMESTAMP(expires_at)) FROM wf_assistant_event WHERE event_id='" +
                  id +
                  "'"
              )
            const original = binding()
            let queued
            if (component === 'java') {
              queued = await api(path, 'POST', { inputId: randomUUID(), content: '再直接回答一次“收到”。' })
              const other = await b('/assistant/sessions', 'POST')
              const otherPath = '/assistant/sessions/' + other.sessionId + '/messages'
              const parallel = await b(otherPath, 'POST', {
                inputId: randomUUID(),
                content: '这是员工乙的独立合成对话，请直接回答“乙已收到”。',
              })
              await until(async () =>
                (await b(otherPath)).find((e) => e.eventId === parallel.eventId && e.closed)
              )
              assert.equal(
                sql(
                  "SELECT first_dispatch IS NULL FROM wf_assistant_event WHERE event_id='" +
                    queued.eventId +
                    "'"
                ),
                '1'
              )
              const threads = [uiSession, sessionId, other.sessionId].map((session) => {
                const snap = head(session)
                assert.equal(snap.threadId, session)
                return {
                  threadId: session,
                  checkpoint: snap.checkpointId,
                  userEvents: snap.state.messages.filter((m) => m.role === 'user').map((m) => m.id),
                }
              })
              assert.equal(new Set(threads.map((t) => t.threadId)).size, 3)
              assert.deepEqual(threads[1].userEvents, [id])
              assert.deepEqual(threads[2].userEvents, [parallel.eventId])
              const inputs = threads.flatMap((t) => t.userEvents)
              assert.equal(new Set(inputs).size, inputs.length)
              evidence.push({
                threads,
                parallelSession: other.sessionId,
                parallelCompletedWhileFirstPaused: true,
                queuedBeforeRestart: queued.eventId,
              })
            }
            const writes = redisWrites()
            const serviceState = () =>
              JSON.parse(readFileSync('.local/assistant-t1/services.json', 'utf8').replace(/^\uFEFF/, ''))
                .processes
            const pids = serviceState()
            let row
            const redisObserved = await observeRecoveryRedis(async () => {
              // Let the reducer drain while the service process is being restarted.
              const restart = spawn(
                'pwsh',
                [
                  '-NoProfile',
                  '-File',
                  'deploy/Start-Assistant-T1.ps1',
                  '-Conversation',
                  '-AllowSyntheticModel',
                  '-RestartComponent',
                  component,
                ],
                { env, stdio: 'inherit', windowsHide: true }
              )
              await new Promise((done, fail) => {
                restart.once('error', fail)
                restart.once('close', (code) => (code === 0 ? done() : fail(Error('restart failed'))))
              })
              for (const old of pids) {
                const current = serviceState().find((p) => p.name === old.name)
                assert.equal(current.id === old.id, old.name !== component)
              }
              unlinkSync(marker)
              row = await until(async () => (await api(path)).find((r) => r.eventId === id && r.closed))
            })
            assert.equal(binding(), original)
            assert.equal(row.resultRef, id + '/reply')
            if (component === 'assistant') assert.match(row.reply, /未取得完整回复/)
            assert.equal(
              readFileSync(gate + '/requests-' + id, 'utf8')
                .trim()
                .split('\n').length,
              1
            )
            const after = redisWrites()
            // Java startup may initialize platform caches. Record those separately from event authentication.
            evidence.push({
              component,
              event: id,
              sessionId,
              original,
              modelRequests: 1,
              reply: row.reply,
              redisBefore: writes,
              redisAfter: after,
              redisObserved,
            })
            if (queued)
              await until(async () => (await api(path)).find((e) => e.eventId === queued.eventId && e.closed))
          } finally {
            if (existsSync(marker)) unlinkSync(marker)
          }
        }
      } finally {
        await api('/logout', 'POST')
        await b('/logout', 'POST')
      }
      assert.deepEqual(counts(), before)
    }
    if (round === 2) await verifyLoss(base, employees, admin, gate, env)
  } finally {
    // Release the actual file owner before reclaiming this run's checkpoint file.
    execFileSync('pwsh', ['-NoProfile', '-File', 'deploy/Stop-Assistant-T1.ps1'], { stdio: 'inherit' })
    for (const suffix of ['', '-wal', '-shm', '.lock']) {
      if (existsSync(checkpoints + suffix)) unlinkSync(checkpoints + suffix)
    }
    for (const u of employees) {
      assert.ok(Number.isSafeInteger(u.userId) && /^[a-z0-9_]+$/.test(u.userName))
      assert.equal(
        sql(
          'SELECT COUNT(*) FROM sys_user WHERE user_id=' + u.userId + " AND user_name='" + u.userName + "'"
        ),
        '1'
      )
      sql(
        'START TRANSACTION; DELETE e FROM wf_assistant_event e JOIN wf_assistant_session s ON s.session_id=e.session_id WHERE s.owner_id=' +
          u.userId +
          '; DELETE FROM wf_assistant_session WHERE owner_id=' +
          u.userId +
          '; COMMIT;'
      )
      assert.equal(sql('SELECT COUNT(*) FROM wf_assistant_session WHERE owner_id=' + u.userId), '0')
    }
    execFileSync('pwsh', ['-NoProfile', '-File', 'deploy/Start-Assistant-T1.ps1', '-Conversation'], {
      env: { ...env, ASSISTANT_MODEL_EMPLOYEES: '' },
      stdio: 'inherit',
    })
  }
}

async function verifyLoss(base, employees, admin, gate, env) {
  const who = employees[0]
  const api = await login(base, who.userName, who.password)
  const post = async (path, content) => api(path, 'POST', { inputId: randomUUID(), content })
  const get = async (path, event) =>
    until(async () => (await api(path)).find((row) => row.eventId === event.eventId && row.closed))
  const { sessionId } = await api('/assistant/sessions', 'POST')
  const path = '/assistant/sessions/' + sessionId + '/messages'
  const marker = gate + '/pause-after-model'
  let loggedOut = false
  const whoPath = '/system/user/' + who.userId
  const sub = await admin(whoPath)
  // Only the two synthetic employee-role links change, using existing platform administration.
  async function roles(values) {
    await admin('/system/user', 'PUT', {
      userId: who.userId,
      userName: who.userName,
      nickName: sub.data.nickName,
      deptId: sub.data.deptId,
      status: sub.data.status,
      roleIds: values,
      postIds: sub.postIds ?? [],
    })
  }
  try {
    const first = await post(path, '请按流程名称“合成差旅报销”查询当前可发起的流程。')
    await get(path, first)
    const ackGate = gate + '/pause-after-result'
    writeFileSync(ackGate, '')
    try {
      const sent = await post(path, '请直接回复“已收到”。')
      await until(() => existsSync(gate + '/java-received-' + sent.eventId))
      const original = await get(path, sent)
      const countBefore = readFileSync(gate + '/reads.jsonl', 'utf8').length
      execFileSync(
        'pwsh',
        [
          '-NoProfile',
          '-File',
          'deploy/Start-Assistant-T1.ps1',
          '-Conversation',
          '-AllowSyntheticModel',
          '-RestartComponent',
          'assistant',
        ],
        { env, stdio: 'inherit' }
      )
      unlinkSync(ackGate)
      const next = await get(path, await post(path, '请直接回答“继续”。'))
      const same = (await api(path)).filter((r) => r.eventId === sent.eventId)
      assert.equal(same.length, 1)
      assert.equal(same[0].reply, original.reply)
      assert.equal(same[0].resultRef, original.resultRef)
      assert.equal(
        readFileSync(gate + '/requests-' + sent.eventId, 'utf8')
          .trim()
          .split('\n').length,
        1
      )
      assert.equal(readFileSync(gate + '/reads.jsonl', 'utf8').length, countBefore)
      evidence.push({
        ackLost: {
          event: sent.eventId,
          resultRef: original.resultRef,
          reply: original.reply,
          recoveredBefore: next.eventId,
          oldModelReplays: 0,
          toolReplays: 0,
          visibleResults: same.length,
        },
      })
    } finally {
      if (existsSync(ackGate)) unlinkSync(ackGate)
    }
    const accessMarkers = () =>
      readdirSync(gate)
        .filter((name) => name.startsWith('thread-access-') || name.startsWith('requests-'))
        .sort()
    const beforeRevocation = accessMarkers()
    assert.match(sessionId, /^[0-9a-f-]{36}$/)
    assert.ok(Number.isSafeInteger(who.userId))
    const target = " WHERE session_id='" + sessionId + "' AND owner_id=" + who.userId
    const revoke = sql(
      'UPDATE wf_assistant_session SET revoked_at=NOW(6)' +
        target +
        ' AND revoked_at IS NULL; SELECT ROW_COUNT()'
    )
    assert.equal(revoke, '1')
    try {
      await assert.rejects(() => api(path))
      await assert.rejects(() => post(path, '这条合成输入应被拒绝'))
      assert.deepEqual(accessMarkers(), beforeRevocation)
      evidence.push({ revokedSession: sessionId, historyRequestsToModel: 0, threadReads: 0 })
    } finally {
      sql('UPDATE wf_assistant_session SET revoked_at=NULL' + target)
    }
    await roles([])
    try {
      const lastRead = readFileSync(gate + '/reads.jsonl', 'utf8').length
      const history = await get(
        path,
        await post(path, '之前查到的报销流程名称是什么？只按刚才读到的记录回答。')
      )
      assert.match(history.reply, /合成差旅报销/)
      const current = await get(path, await post(path, '我在原平台改了。请核实现在可发起的报销流程。'))
      assert.match(current.reply, /无法|不能|无权|权限|不可|没有可/)
      assert.equal(readFileSync(gate + '/reads.jsonl', 'utf8').length, lastRead)
      evidence.push({ revokedTool: { history: history.reply, current: current.reply, newReads: 0 } })
    } finally {
      await roles(sub.roleIds)
    }
    writeFileSync(marker, '')
    const pending = await post(path, '请按名称查询“合成差旅报销”。')
    await until(() => existsSync(gate + '/model-returned-' + pending.eventId))
    const reads = readFileSync(gate + '/reads.jsonl', 'utf8').length
    await api('/logout', 'POST')
    loggedOut = true
    unlinkSync(marker)
    const closed = () =>
      sql(
        "SELECT closed_at IS NOT NULL AND result_text IS NULL FROM wf_assistant_event WHERE event_id='" +
          pending.eventId +
          "'"
      )
    await until(() => closed() === '1')
    assert.equal(readFileSync(gate + '/reads.jsonl', 'utf8').length, reads)
    assert.equal(
      readFileSync(gate + '/requests-' + pending.eventId, 'utf8')
        .trim()
        .split('\n').length,
      1
    )
    const relogin = await login(base, who.userName, who.password)
    try {
      const previous = await relogin(path)
      assert.ok(previous.some((row) => row.eventId === first.eventId))
      // Restart the Java side with the unified model policy disabled.
      execFileSync(
        'pwsh',
        [
          '-NoProfile',
          '-File',
          'deploy/Start-Assistant-T1.ps1',
          '-Conversation',
          '-RestartComponent',
          'java',
        ],
        { env, stdio: 'inherit' }
      )
      const denied = await relogin(path, 'POST', { inputId: randomUUID(), content: '本条为合成政策拒绝用例' })
      const row = await until(async () =>
        (await relogin(path)).find((e) => e.eventId === denied.eventId && e.closed)
      )
      assert.equal(row.reply, null)
      assert.ok(!existsSync(gate + '/requests-' + denied.eventId))
      assert.ok(!existsSync(gate + '/thread-access-' + denied.eventId))
      evidence.push({
        originalLoginInvalid: { event: pending.eventId, subsequentModel: 0, subsequentTools: 0 },
        policyDenied: { event: denied.eventId, model: 0, reply: null },
        reopenedSession: sessionId,
      })
    } finally {
      await relogin('/logout', 'POST')
    }
  } finally {
    if (existsSync(marker)) unlinkSync(marker)
    if (!loggedOut) await api('/logout', 'POST')
  }
}

for (const round of [1, 2]) {
  if (round === 1 && process.env.ASSISTANT_RECLAIM_MANIFEST) {
    const admin = await login(base, process.env.WORKFLOW_E2E_USERNAME, process.env.WORKFLOW_E2E_PASSWORD)
    try {
      await cleanupFixture(admin, process.env.ASSISTANT_RECLAIM_MANIFEST)
    } finally {
      await admin('/logout', 'POST')
    }
  }
  await withEmployees(base, '.local/assistant-t1/t2-' + runId + '-' + round + '.json', (...args) =>
    verify(...args, round)
  )
  writeFileSync('.local/assistant-t1/t2-evidence-' + runId + '.json', JSON.stringify(evidence, null, 2))
}
