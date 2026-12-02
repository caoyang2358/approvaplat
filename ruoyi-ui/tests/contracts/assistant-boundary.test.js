import test from 'node:test'
import assert from 'node:assert/strict'
import { allowWebRequest } from '../../proxy/assistant-boundary.mjs'

test('public proxies reject private assistant paths before rewriting', () => {
  for (const url of [
    '/internal/assistant/context',
    '/prod-api/internal/assistant/mcp',
    '/dev-api/internal/assistant/events',
    '/prod-api%2Finternal/assistant/mcp',
    '/prod-api/%69nternal/assistant/mcp',
    '/prod-api/internal%252fassistant/mcp'
  ]) {
    const request = { url, headers: {} }
    assert.equal(allowWebRequest(request), false, url)
  }
})

test('public requests cannot carry assistant, forwarding, or client identity headers', () => {
  const request = {
    url: '/prod-api/captchaImage',
    headers: {
      'x-approva-service-key': 'forged-service-key',
      'x-approva-event-ref': 'forged-event',
      'x-forwarded-for': '127.0.0.1',
      forwarded: 'for=127.0.0.1',
      authorization: 'Bearer employee-token'
    }
  }

  assert.equal(allowWebRequest(request), true)
  assert.deepEqual(request.headers, { authorization: 'Bearer employee-token' })
})

test('normal encoded browser paths remain routable', () => {
  assert.equal(allowWebRequest({ url: '/prod-api/workflow/process/list?pageNum=1', headers: {} }), true)
  assert.equal(allowWebRequest({ url: '/assets/%E4%B8%AD%E6%96%87.png', headers: {} }), true)
})
