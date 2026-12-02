// T0 offline checks against the signed application and model-side contracts.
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
  assign_files: { draftId, expectedRevision: 7, items: [{ fileRef: 'file-1', field: 'invoice' }] },
  prepare_review: { draftId, expectedRevision: 7 }
}

assert.equal(contractVersion, 1)
assert.equal(new Set(tools.map(tool => tool.name)).size, 11)
assert.equal(tools.length, 11)
assert.deepEqual(tools.filter(t => t.access === 'guarded').map(t => t.name).sort(), Object.keys(inputs).sort())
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
  }
  if (['agent', 'guarded'].includes(tool.access)) visible.push(tool.name)
}
assert.deepEqual(tools.filter(t => t.access === 'internal').map(t => t.name).sort(),
  ['get_submission_result', 'submit_reviewed'])
assert.equal(control.name, 'handle_review_request')
visible.push(control.name)
assert.equal(new Set(visible).size, 10)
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
assert.ok(validateControl({ purpose: 'withdraw_exclusion', draftId, reviewId: 'r1' }))
assert.ok(!validateControl({ purpose: 'withdraw_exclusion', draftId }))
assert.ok(!validateControl({ purpose: 'submit_reviewed', draftId }))
console.log('PASS: 22 MCP schemas, 4 guarded projections, State v2, local control input')
console.log('PASS: 4 model/wire requestKey comparisons, Case root, control purpose and review binding, 2 internal exclusions (static catalog)')
