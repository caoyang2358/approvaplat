// Shared by both browser proxies. Examine the request target before proxy rewriting.
export function allowWebRequest(req) {
  for (const name of Object.keys(req.headers)) {
    if (name.startsWith('x-approva-') || name === 'forwarded' || name.startsWith('x-forwarded-')) delete req.headers[name]
  }
  const raw = req.url.split('?', 1)[0]
  if (!raw.startsWith('/') || /[%](?:2f|5c|25)|[\\;]/i.test(raw)) return false
  let path
  try { path = decodeURIComponent(raw) } catch { return false }
  if (path.includes('\\') || path.includes(';') || path.includes('//') || /(?:^|\/)\.{1,2}(?:\/|$)/.test(path)) return false
  return !/^\/(?:(?:prod-api|dev-api)\/)?internal(?:\/|$)/i.test(path)
}
