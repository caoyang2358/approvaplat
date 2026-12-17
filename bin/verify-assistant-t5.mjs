import assert from 'node:assert/strict'
import { randomUUID, randomBytes } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { readFileSync, writeFileSync } from 'node:fs'
import { bpmn } from '../ruoyi-ui/tests/e2e/fixtures/draft-bpmn.js'
import { login } from './assistant-fixtures.mjs'

const registration = JSON.parse(readFileSync(process.env.WORKFLOW_VERIFICATION_STATE_PATH,'utf8').replace(/^\uFEFF/,''))
assert.equal(registration.status,'active')
assert.equal(process.env.WORKFLOW_DEVELOPMENT_TEST_OPT_IN,'approvaplat:'+registration.runId)
const { chromium, expect } = createRequire(new URL('../ruoyi-ui/package.json',import.meta.url))('@playwright/test')
const base = 'http://127.0.0.1:1024'
const prefix = 't5_'+randomBytes(6).toString('hex')
const evidence = { runId:registration.runId,prefix,accounts:[],messages:[] }
const save = () => writeFileSync('.local/'+prefix+'.json', JSON.stringify(evidence,null,2))
const sql = input => execFileSync('docker',['compose','exec','-T','mysql','sh','-lc',
  'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --default-character-set=utf8mb4 -BN -uroot "$MYSQL_DATABASE"'],
  { input,encoding:'utf8',windowsHide:true }).trim()
assert.equal(sql('select concat(@@server_uuid,"|",database())'),'1e14f985-e282-11f1-8c03-ee176c713462|approvaplat')
const draftPath='/workflow/process/draft'
const password=randomBytes(12).toString('base64url')+'X!'
const hash=execFileSync('java',['-cp',process.env.T5_LIB+'/*','bin/T5FixturePassword.java'],{input:password,encoding:'utf8'}).trim()
assert.match(hash,/^\$2[aby]\$\d\d\$[./a-zA-Z0-9]{53}$/)

async function employee(label,roles) {
  const name=prefix+label
  const id=Number(sql(`START TRANSACTION;
    INSERT INTO sys_user(user_name,nick_name,password,pwd_update_date,create_by,create_time)
    VALUES('${name}','${name}','${hash}',NOW(),'${prefix}',NOW());
    SET @uid=LAST_INSERT_ID();
    INSERT INTO sys_user_role(user_id,role_id) SELECT @uid, role_id FROM sys_role
      WHERE role_key IN (${roles.map(r=>"'workflow_"+r+"'").join(',')}) AND status='0';
    COMMIT; SELECT @uid;`))
  assert.ok(id>1)
  evidence.accounts.push({id,name})
  save()
  const api=await login(base,name,password)
  const info=await api('/getInfo')
  assert.equal(info.user.userId,id)
  assert.ok(!info.permissions.includes('*:*:*'))
  return {api,name,id}
}

async function deploy(admin,user) {
  await admin('/workflow/category','POST',{code:prefix,categoryName:prefix})
  const key=prefix+'_supply', name='合成设备领用'+prefix.slice(-5)
  const xml=bpmn(key).replace('草稿整链回归',name).replace('value="PUBLIC"','value="USERS"')
    .replace('name="approva.startScope.targetIds" value=""','name="approva.startScope.targetIds" value="'+user.id+'"')
    .replace('</extensionElements></startEvent>','<flowable:formProperty id="purpose" name="申请事由" type="string" required="true" readable="true" writable="true"/></extensionElements></startEvent>')
  const model=(await admin('/workflow/model','POST',{modelKey:key,modelName:name,category:prefix,formType:2})).data
  evidence.modelId=model.modelId
  save()
  const revision=(await admin('/workflow/model/'+model.modelId)).data.revision
  await admin('/workflow/model/save','POST',{modelId:model.modelId,expectedRevision:revision,bpmnXml:xml})
  const deployment=(await admin('/workflow/model/deploy?modelId='+model.modelId,'POST')).data.deploymentId
  assert.match(deployment,/^[a-f0-9-]{36}$/)
  evidence.deployment=deployment
  save()
  const rules=JSON.parse(sql(`SELECT convert(bytes_ using utf8mb4) from ACT_GE_BYTEARRAY a join ACT_RE_DEPLOYMENT d
    on d.ID_=a.DEPLOYMENT_ID_ where d.PARENT_DEPLOYMENT_ID_='${deployment}' and a.NAME_='approvaplat/participants-v1.json'`))
  assert.deepEqual(rules.map(r=>[r.ruleType,r.targetIds]),[['USERS',String(user.id)],['STARTER','']])
  const definition=sql(`SELECT ID_ FROM ACT_RE_PROCDEF WHERE DEPLOYMENT_ID_='${deployment}'`)
  assert.ok(definition.startsWith(key+':'))
  evidence.definition=definition
  evidence.name=name
  save()
}

async function signIn(page,user) {
  await page.goto('/login?redirect=/assistant')
  await page.getByRole('textbox',{name:'账号'}).fill(user.name)
  await page.getByRole('textbox',{name:'密码'}).fill(password)
  await page.getByRole('button',{name:'登录'}).click()
  await page.waitForURL('**/assistant')
}

async function message(api,content,session='') {
  const path='/assistant/sessions'
  const event=await api(path+(session?'/'+session:'')+'/messages','POST',{inputId:randomUUID(),content})
  for(let i=0;i<190;i++){
    await new Promise(resolve=>setTimeout(resolve,1000))
    const item=(await api(path+'/'+event.sessionId+'/messages')).find(row=>row.eventId===event.eventId)
    if(item?.closed) {
      evidence.messages.push({event,content,reply:item.reply})
      save()
      console.log(event.eventId,item.reply)
      return {...item,session:event.sessionId}
    }
  }
  throw Error('Employee turn not delivered')
}

async function isolatedTransactions(user) {
  const {id}=user
  const api=(...args)=>user.api(...args)
  const browser=await chromium.launch({channel:'msedge'})
  const page=await browser.newPage({baseURL:base})
  const cases=evidence.cases=[]
  const op='wf_assistant_submission_operation'
  const review='wf_assistant_review'
  const draft='wf_process_draft'
  const faults=[
    ['claim_gap','AFTER',op,"OLD.claimed_at IS NULL AND NEW.claimed_at IS NOT NULL"],
    ['expired','AFTER',op,"OLD.claimed_at IS NULL AND NEW.claimed_at IS NOT NULL"],
    ['engine','BEFORE',draft,"NEW.draft_status='SUBMITTED' AND EXISTS (SELECT 1 FROM ACT_HI_PROCINST WHERE PROC_INST_ID_=NEW.submitted_process_instance_id)"],
    ['draft','AFTER',draft,"NEW.draft_status='SUBMITTED'"],
    ['consume','BEFORE',review,'NEW.consumed_at IS NOT NULL'],
    ['receipt','BEFORE',op,"NEW.outcome='succeeded'"],
    ['before_commit','AFTER',op,"NEW.outcome='succeeded'"]
  ]
  const form={expectedVersion:1,variables:{requestTitle:'合成领用',purpose:'临时办公'},multiInstanceUserIds:{}}
  async function present(d) {
    const result=await message(api,'读取我本人的草稿 '+d+' ，内容已确认，请直接生成完整审阅卡，不改任何值。')
    assert.ok(result.cards?.length)
    const r=result.cards.at(-1).content.reviewId
    await page.evaluate(([key,s])=>sessionStorage.setItem(key,s),['assistant-session-'+id,result.session])
    const response=page.waitForResponse(res=>res.url().endsWith('/reviews/'+r+'/present'),{timeout:16000})
    await page.reload()
    const {presentationEventId}=await (await response).json()
    await expect(page.getByRole('button',{name:'确认提交'}).last()).toBeEnabled()
    return {r,p:presentationEventId,session:result.session,url:'/assistant/sessions/'+result.session+'/reviews/'+r+'/click'}
  }
  try {
    await signIn(page,user)
    for(const [name,timing,table,condition] of [...faults,['original_first'],['race']]) {
      const d=(await api(draftPath,'POST',{processDefinitionId:evidence.definition,variables:form.variables})).data.draftId
      assert.match(d,/^[a-f0-9-]{36}$/)
      const row={name,d}
      cases.push(row)
      save()
      const {r,p,session,url}=await present(d)
      const body={inputId:randomUUID(),presentationEventId:p}
      const where="owner_id="+id+" AND draft_id='"+d+"'"
      const outcome=()=>sql("SELECT outcome FROM "+op+" WHERE "+where)
      const path=draftPath+'/'+d
      const count=()=>sql("SELECT COUNT(*) FROM ACT_HI_PROCINST WHERE PROC_DEF_ID_='"+evidence.definition+"'")
      Object.assign(row,{r,p,session})
      save()
      assert.equal(outcome(),'')
      if(name==='original_first'){
        const modified={...form,variables:{...form.variables,purpose:'原页更新'}}
        await api(path,'PUT',modified)
        await assert.rejects(api(url,'POST',body))
        assert.equal((await api(path)).data.variables.purpose,'原页更新')
        const newer=await present(d)
        const launched=await api(path+'/submit','POST',{...modified,expectedVersion:2})
        await assert.rejects(api(newer.url,'POST',{inputId:randomUUID(),presentationEventId:newer.p}))
        assert.equal(outcome(),'')
        assert.equal(count(),'1')
        row.original=launched.data.processInstanceId
      } else if(name==='race'){
        const second=await present(d)
        assert.notEqual(r,second.r)
        await assert.rejects(api(url,'POST',{...body,presentationEventId:second.p}))
        await assert.rejects(admin(url,'POST',body))
        const results=await Promise.allSettled([api(url,'POST',body),api(url,'POST',body),
          api(url,'POST',{...body,inputId:randomUUID()}),api(second.url,'POST',{inputId:randomUUID(),presentationEventId:second.p})])
        row.race=results.map(x=>x.value?.outcome||'denied')
        assert.equal(outcome(),'succeeded')
        assert.equal(count(),'2')
      } else {
        const trigger=prefix+'_'+name
        const col=table===draft?'owner_user_id':'owner_id'
        const action=name==='claim_gap'?'DO SLEEP(17)':name==='expired'
          ? `UPDATE ${review} SET expires_at=CURRENT_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE ${where} AND review_id='${r}'`
          : `SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='${trigger}'`
        sql(`DELIMITER $
          CREATE TRIGGER ${trigger} ${timing} UPDATE ON ${table} FOR EACH ROW
          BEGIN
            IF NEW.${col}=${id} AND NEW.draft_id='${d}' AND ${condition} THEN
              ${action};
            END IF;
          END$
          DELIMITER ;
        `.replaceAll(/^[ ]+/gm,''))
        try {
          const answer=await api(url,'POST',body)
          if(name==='expired'){
            assert.equal(answer.outcome,'rejected')
            assert.equal(answer.reasonCode,'REVIEW_INVALID')
            assert.equal(outcome(),'rejected')
            assert.equal(count(),'0')
            row.rejection=answer
            save()
            continue
          }
          assert.equal(answer.outcome,'pending')
          if(name==='claim_gap') await new Promise(resolve=>setTimeout(resolve,3000))
          row.trigger=sql(`SELECT COUNT_STAR,SUM_ERRORS FROM performance_schema.events_statements_summary_by_program
            WHERE OBJECT_TYPE='TRIGGER' AND OBJECT_SCHEMA=DATABASE() AND OBJECT_NAME='${trigger}'`)
          console.log(name,row.trigger)
          if(name!=='claim_gap') assert.match(row.trigger,/^\d+\t1$/)
        } finally { sql('DROP TRIGGER '+trigger) }
        const state=sql(`SELECT d.draft_status,d.revision_no,d.submitted_process_instance_id IS NULL,r.consumed_at IS NULL,
          o.outcome,o.claimed_at IS NOT NULL,o.instance_id IS NULL,e.presentation_id='${p}',o.authorization_event_id,o.operation_id
          FROM ${draft} d JOIN ${review} r ON r.draft_id=d.draft_id JOIN ${op} o ON o.review_id=r.review_id
          JOIN wf_assistant_event e ON e.event_id=o.authorization_event_id WHERE d.draft_id='${d}' AND d.owner_user_id=${id}`)
        row.state=state.split('\t')
        save()
        assert.deepEqual(row.state.slice(0,8),['ACTIVE','1','1','1','reserved','1','1','1'])
        assert.equal(count(),'0')
        assert.equal(sql("SELECT COUNT(*) FROM ACT_RU_EXECUTION WHERE PROC_DEF_ID_='"+evidence.definition+"'"),'0')
        if(name==='claim_gap'){
          await api(url,'POST',body)
          const event=row.state[8]
          assert.ok(!readFileSync('.local/logs/assistant.err.log','utf8').includes('MCP HTTP POST event='+event))
          assert.ok(!readFileSync('.local/logs/backend.out.log','utf8').includes('assistant formal start event='+event))
          row.sent=0
        }
        if(name==='engine'){
          await assert.rejects(api(path,'PUT',form))
          await assert.rejects(api(path+'?expectedVersion=1','DELETE'))
          await assert.rejects(api(path+'/submit','POST',form))
          await api(url,'POST',body)
          await api('/assistant/sessions/'+session,'DELETE')
          sql(`UPDATE ${review} SET expires_at=CURRENT_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE ${where} AND review_id='${r}'`)
          await api('/logout','POST')
          user.api=await login(base,user.name,password)
          await message(user.api,'请仅查询本人草稿 '+d+' 的原提交结果，不修改，不关闭。')
          assert.equal(outcome(),'reserved')
        }
        const intent=name==='receipt'?'明确要求重新审阅':'明确要求继续修改普通字段，稍后再给新值'
        await message(user.api,'我对本人草稿 '+d+' 的未决提交，'+intent+'。请先核对原操作并关闭未受理预留。')
        row.closed=outcome()
        console.log(name,row.closed)
        save()
        assert.equal(row.closed,'confirmed_not_started')
      }
      save()
    }
  } finally {await browser.close()}
}

async function browserCheck(user) {
  const browser=await chromium.launch({channel:'msedge'})
  try {
    const page=await browser.newPage({baseURL:base})
    page.on('pageerror',e=>console.log(e.message))
    await signIn(page,user)
    let n=0
    async function say(text) {
      await page.locator('textarea').fill(text)
      await page.locator('button.send').click()
      const reply=page.locator('.assistant-message .reply-body').nth(n++)
      await expect(reply).toBeVisible({timeout:15000})
      await expect(reply).not.toHaveText('正在处理…',{timeout:200000})
      const row={text,reply:await reply.innerText()}
      evidence.messages.push(row)
      save()
      console.log(row)
    }
    const rows=async()=> (await user.api(draftPath+'/list')).rows
    await say('我需要申请一台设备，请按完整名称“'+evidence.name+'”查找并推荐，告诉我表单要填什么，先不建稿。')
    assert.equal((await rows()).length,0)
    await say('确认选择'+evidence.name+'，先保存标题“显示器领用”，事由等我补充。')
    const [d]=await rows()
    assert.equal(d.processDefinitionKey,prefix+"_supply")
    assert.equal(d.revisionNo,1)
    await page.route('**/reviews/*/present',route=>route.abort(),{times:1})
    await say('继续这笔，事由为临时办公，请保存并确认提交这份申请。')
    const card=page.getByRole('region',{name:'申请审阅'}).last()
    const button=card.getByRole('button',{name:'确认提交'})
    await expect(card.getByRole('alert')).toBeVisible()
    await expect(button).toBeDisabled()
    await page.reload()
    await expect(button).toBeEnabled({timeout:10000})
    const reviewState=()=>sql(`SELECT review_id,revision_no,TIMESTAMPDIFF(SECOND,created_at,expires_at)
      FROM wf_assistant_review WHERE owner_id=${user.id} AND draft_id='${d.draftId}' ORDER BY created_at`)
    const first=reviewState()
    assert.match(first,/^[a-f0-9-]{36}\t2\t1800$/)
    await say('请把刚才这笔申请的事由改为“新工位办公”，保存并重新生成审阅卡。')
    await expect(card.getByText('新工位办公',{exact:true})).toBeVisible()
    await expect(button).toBeEnabled({timeout:10000})
    evidence.cards=reviewState().split('\n')
    assert.equal(evidence.cards.length,2)
    assert.equal(evidence.cards[0],first)
    assert.match(evidence.cards[1],/\t3\t1800$/)
    assert.equal(sql(`SELECT COUNT(*) FROM wf_assistant_submission_operation WHERE owner_id=${user.id}`),'0')
    await button.click()
    await expect(card.getByText('已发起',{exact:true})).toBeVisible({timeout:50000})
    await page.reload()
    await expect(page.getByText('已发起',{exact:true})).toBeVisible({timeout:15000})
    await page.waitForTimeout(16000)
    const detail=(await user.api(draftPath+'/'+d.draftId)).data
    assert.equal(detail.status,'SUBMITTED')
    const own=await user.api('/workflow/process/ownList')
    assert.ok(JSON.stringify(own.rows).includes(detail.processInstanceId))
    evidence.instance=detail.processInstanceId
    evidence.draft=d.draftId
    save()
    const calls=name=>readFileSync('.local/logs/assistant.err.log','utf8').split('\n').filter(line=>line.includes('MCP HTTP POST') &&
      line.includes('tool='+name) && evidence.events.some(event=>line.includes(event))).length
    function record(){
      evidence.events=sql(`SELECT e.event_id FROM wf_assistant_event e JOIN wf_assistant_session s
        ON e.session_id=s.session_id WHERE s.owner_id=${user.id}`).split('\n')
      evidence.counts=[calls('submit_reviewed'),readFileSync('.local/logs/backend.out.log','utf8').split('\n')
        .filter(line=>line.includes('assistant formal start event=') && evidence.events.some(event=>line.includes(event))).length,
        Number(sql(`SELECT COUNT(*) FROM wf_assistant_submission_operation WHERE owner_id=${user.id}`)),
        Number(sql(`SELECT COUNT(*) FROM ACT_HI_PROCINST WHERE PROC_DEF_ID_='${evidence.definition}'`)),calls('get_submission_result')]
      save()
      console.log('counters',evidence.counts)
    }
    record()
    assert.deepEqual(evidence.counts,[1,1,1,1,0])
    await say('请只核对刚才显示器领用这笔是否已经正式发起。')
    record()
    assert.deepEqual(evidence.counts,[1,1,1,1,1])
    assert.match(evidence.messages.at(-1).reply,/已(经)?正式发起/)
    assert.doesNotMatch(evidence.messages.at(-1).reply,/尚未|未发起|待确认|请.*点击确认/)
  } finally { await browser.close() }
}

let admin,user
console.log(prefix)
try {
  admin=(await employee('d',['designer'])).api
  user=await employee('a',['starter','approver'])
  await deploy(admin,user)
  if(process.argv[2]==='browser') await browserCheck(user)
  else if(process.argv[2]==='atomic') await isolatedTransactions(user)
  else throw Error('No mode')
} finally {
  try {
    if(user && evidence.definition) {
      const ids=sql(`SELECT PROC_INST_ID_ FROM ACT_HI_PROCINST WHERE PROC_DEF_ID_='${evidence.definition}' AND START_USER_ID_='${user.id}' AND END_TIME_ IS NULL`)
      for(const id of ids.split('\n').filter(Boolean)) await user.api('/workflow/task/stopProcess','POST',{processInstanceId:id.trim(),comment:'T5 '+prefix+' 隔离测试结束'})
      for(const d of (await user.api(draftPath+'/list')).rows) {
        if(d.processDefinitionKey===prefix+"_supply" && sql(`select count(*) from wf_assistant_submission_operation where owner_id=${user.id} and draft_id='${d.draftId}' and outcome='reserved'`)==='0')
          await user.api(draftPath+'/'+d.draftId+'?expectedVersion='+d.revisionNo,'DELETE')
      }
    }
  } finally {
    try {
      if(admin && (!evidence.definition || sql(`SELECT COUNT(*) FROM ACT_HI_PROCINST WHERE PROC_DEF_ID_='${evidence.definition}'`)==='0')) {
        if(evidence.deployment) await admin('/workflow/deploy/'+evidence.deployment,'DELETE')
        if(evidence.modelId) await admin('/workflow/model/'+evidence.modelId,'DELETE')
        const category=(await admin('/workflow/category/list?code='+prefix)).rows.find(row=>row.code===prefix)
        if(category) await admin('/workflow/category/'+category.categoryId,'DELETE')
      }
    } catch { console.log('Retention check required',prefix) }
    for(const {id,name} of evidence.accounts) {
      sql(`START TRANSACTION; delete r from sys_user_role r join sys_user u on u.user_id=r.user_id where u.user_id=${id} and u.user_name='${name}' and u.create_by='${prefix}';
        update sys_user set status='1',del_flag='2',password='' where user_id=${id} and user_name='${name}' and create_by='${prefix}'; COMMIT;`)
    }
    save()
  }
}
