// Offline checks against the signed application and model-side contracts.
const assert = require('node:assert/strict')
const { createRequire } = require('node:module')
const { resolve } = require('node:path')
const fromUi = createRequire(resolve(__dirname, '../ruoyi-ui/package.json'))
const Ajv = fromUi('ajv')
const ajv = new Ajv({ allErrors: true })
const root = '../docs/specs/travel-expense-assistant'
const { tools, contractVersion } = require(root + '/tool-contracts.json')
const control = require(root + '/handle-review-request.contract.json')
const state = ajv.compile(require(root + '/application-state.schema.json'))
const draftId = 'a13aebe2-8495-4e74-8cbe-214ab55382aa'
const inputs = {
  create_draft: { definitionId: 'definition-1', deploymentId: 'deploy-1', fields: { amount: 860 } },
  patch_draft: { draftId, expectedRevision: 7, changes: { fields: { amount: 860 } } },
  prepare_review: { draftId, expectedRevision: 7 }
}

assert.equal(contractVersion, 2)
assert.equal(new Set(tools.map(tool => tool.name)).size, 9)
assert.equal(tools.length, 9)
assert.deepEqual(tools.filter(t => t.access === 'guarded').map(t => t.name).sort(), Object.keys(inputs).sort())
const retired = ['read_file_content', 'assign_files']
assert.ok(tools.every(t => !retired.includes(t.name)))
const visible = []
for (const tool of tools) {
  const wire = ajv.compile(tool.inputSchema)
  ajv.compile(tool.outputSchema)
  if (tool.access === 'guarded') {
    const model = ajv.compile(tool.modelInputSchema)
    const proposal = inputs[tool.name]
    const bound = { ...proposal, requestKey: 't0-key' }
    assert.ok(model(proposal), tool.name)
    assert.ok(!model(bound), tool.name)
    assert.ok(!wire(proposal), tool.name)
    assert.ok(wire(bound), tool.name)
    const obsolete = tool.name === 'prepare_review' ? { exclusions: [] } : { files: [{ fileRef: 'F1' }] }
    assert.ok(!model({ ...proposal, ...obsolete }))
    assert.ok(!wire({ ...bound, ...obsolete }))
  }
  if (['agent', 'guarded'].includes(tool.access)) visible.push(tool.name)
}
assert.deepEqual(tools.filter(t => t.access === 'internal').map(t => t.name).sort(),
  ['get_submission_result', 'submit_reviewed'])
assert.equal(control.name, 'handle_review_request')
visible.push(control.name)
assert.equal(new Set(visible).size, 8)
const checkView = names => {
  assert.ok(!names.includes('submit_reviewed') && !names.includes('get_submission_result'))
}
checkView(visible)
for (const internal of ['submit_reviewed', 'get_submission_result']) {
  assert.throws(() => checkView([...visible, internal]), assert.AssertionError)
}

const message = { schemaVersion: 2, messages: [{ role: 'user', id: 'e1', content: '去杭州' }] }
assert.ok(state(message))
assert.ok(!state({ ...message, cases: [] }))
const validateControl = ajv.compile(control.modelInputSchema)
const purposes = ['check_submission', 'resume_fields', 'resume_review']
assert.deepEqual(Object.keys(control.purposes), purposes)
for (const purpose of purposes) assert.ok(validateControl({ purpose, draftId }))
for (const purpose of ['withdraw_exclusion', 'resume_files', 'submit_reviewed']) {
  assert.ok(!validateControl({ purpose, draftId, reviewId: 'r1' }))
}
assert.ok(!state({ schemaVersion: 2, messages: [{ role: 'user', id: 'e1', fileRefs: ['F1'] }] }))
console.log('PASS: 9 MCP tools, 3 guarded projections, 2 internal tools, 3 local purposes, State v2, no attachment actions')
