import http from 'node:http';
import https from 'node:https';
import { readFileSync } from 'node:fs';
import { allowWebRequest } from '../ruoyi-ui/proxy/assistant-boundary.mjs';
import { createReadStream } from 'node:fs';
import { realpath, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const projectRoot = fileURLToPath(new URL('../', import.meta.url));
const staticRoot = path.join(projectRoot, 'ruoyi-ui', 'dist');
const webPort = readPort('WEB_PORT', 1024);
const backendPort = readPort('BACKEND_PORT', 18080);
const backendTls = process.env.BACKEND_TLS === 'true';
if (backendTls && !process.env.BACKEND_CA_FILE) throw new Error('BACKEND_CA_FILE is required for HTTPS backend');
const backendAgentOptions = backendTls
  ? { ca: readFileSync(process.env.BACKEND_CA_FILE), rejectUnauthorized: true }
  : {};
const proxyPrefixes = ['/prod-api', '/dev-api'];
const timeout = 60_000;
const mimeTypes = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.xml': 'application/xml; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.avif': 'image/avif',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.otf': 'font/otf',
  '.wasm': 'application/wasm',
  '.pdf': 'application/pdf',
  '.mp4': 'video/mp4',
  '.webm': 'video/webm',
  '.mp3': 'audio/mpeg',
  '.wav': 'audio/wav',
};

function readPort(name, fallback) {
  const value = Number(process.env[name] || fallback);
  if (!Number.isInteger(value) || value < 1 || value > 65535) {
    throw new Error(`${name} must be an integer between 1 and 65535`);
  }
  return value;
}

function reply(res, status, message, headers = {}) {
  if (res.destroyed) return;
  if (res.headersSent) {
    res.destroy();
    return;
  }
  res.writeHead(status, {
    'Content-Type': 'text/plain; charset=utf-8',
    'X-Content-Type-Options': 'nosniff',
    ...headers,
  });
  res.end(message);
}

// Hop-by-hop headers belong to each individual connection, not the proxy target.
function proxyHeaders(headers) {
  const result = { ...headers };
  const connectionHeaders = String(headers.connection || '').split(',');
  for (const name of [
    ...connectionHeaders,
    'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
    'te', 'trailer', 'transfer-encoding', 'upgrade',
  ]) {
    delete result[name.trim().toLowerCase()];
  }
  return result;
}

function proxy(req, res, prefix) {
  // Slice the original request target so query strings and escaped bytes survive.
  const target = req.url.slice(prefix.length);
  const upstream = (backendTls ? https : http).request({
    hostname: '127.0.0.1',
    port: backendPort,
    path: !target || target.startsWith('?') ? `/${target}` : target,
    method: req.method,
    ...backendAgentOptions,
    headers: {
      ...proxyHeaders(req.headers),
      host: `127.0.0.1:${backendPort}`,
    },
  }, (response) => {
    if (res.destroyed) {
      response.destroy();
      return;
    }
    res.writeHead(response.statusCode || 502, proxyHeaders(response.headers));
    response.on('error', () => reply(res, 502, 'Backend response interrupted'));
    response.pipe(res);
  });

  upstream.setTimeout(timeout, () => upstream.destroy(new Error('Backend timeout')));
  upstream.on('error', () => reply(res, 502, 'Backend unavailable or timed out'));
  req.on('aborted', () => upstream.destroy());
  req.on('error', () => upstream.destroy());
  res.on('close', () => {
    if (!res.writableFinished) upstream.destroy();
  });
  req.pipe(upstream);
}

function isWithinRoot(file) {
  const relative = path.relative(staticRoot, file);
  return relative === '' || (!relative.startsWith(`..${path.sep}`)
    && relative !== '..' && !path.isAbsolute(relative));
}

async function findFile(file) {
  try {
    // Resolve symlinks as well as lexical traversal before serving a file.
    const resolved = await realpath(file);
    if (!isWithinRoot(resolved)) return null;
    const details = await stat(resolved);
    return details.isFile() ? { file: resolved, size: details.size } : null;
  } catch (error) {
    if (['ENOENT', 'ENOTDIR'].includes(error.code)) return null;
    throw error;
  }
}

async function serveStatic(req, res, pathname) {
  if (!['GET', 'HEAD'].includes(req.method)) {
    reply(res, 405, 'Method not allowed', { Allow: 'GET, HEAD' });
    return;
  }

  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    reply(res, 400, 'Invalid URL encoding');
    return;
  }
  if (decoded.includes('\0') || decoded.includes('\\')
    || decoded.split('/').some((part) => part.startsWith('.'))) {
    reply(res, 403, 'Forbidden path');
    return;
  }

  const requestedFile = path.resolve(staticRoot, `.${decoded}`);
  if (!isWithinRoot(requestedFile)) {
    reply(res, 403, 'Forbidden path');
    return;
  }

  let found = await findFile(decoded.endsWith('/')
    ? path.join(requestedFile, 'index.html') : requestedFile);
  const htmlNavigation = String(req.headers.accept || '').includes('text/html')
    && (!req.headers['sec-fetch-mode'] || req.headers['sec-fetch-mode'] === 'navigate');
  const looksLikeAsset = path.posix.extname(decoded) !== ''
    || /^\/(assets|static)(\/|$)/.test(decoded);
  if (!found && htmlNavigation && !looksLikeAsset) {
    found = await findFile(path.join(staticRoot, 'index.html'));
  }
  if (!found) {
    reply(res, 404, 'Not found');
    return;
  }

  const extension = path.extname(found.file).toLowerCase();
  res.writeHead(200, {
    'Content-Type': mimeTypes[extension] || 'application/octet-stream',
    'Content-Length': found.size,
    'Cache-Control': extension === '.html' ? 'no-cache' : 'public, max-age=3600',
    'X-Content-Type-Options': 'nosniff',
  });
  if (req.method === 'HEAD') {
    res.end();
    return;
  }
  const stream = createReadStream(found.file);
  stream.on('error', () => reply(res, 500, 'Cannot read file'));
  res.on('close', () => stream.destroy());
  stream.pipe(res);
}

const server = http.createServer(async (req, res) => {
  try {
    if (!req.url?.startsWith('/')) {
      reply(res, 400, 'Invalid request target');
      return;
    }
    if (!allowWebRequest(req)) { reply(res, 403, 'Forbidden'); return; }
    const rawPath = req.url.split('?', 1)[0];
    const prefix = proxyPrefixes.find((value) => rawPath === value
      || rawPath.startsWith(`${value}/`));
    if (prefix) {
      proxy(req, res, prefix);
      return;
    }
    // Keep the raw path until containment checks; URL normalization can hide '..'.
    await serveStatic(req, res, rawPath);
  } catch (error) {
    console.error('Local server request failed:', error.message);
    reply(res, 500, 'Internal server error');
  }
});

server.on('error', (error) => {
  console.error(`Local server failed: ${error.message}`);
  process.exitCode = 1;
});
server.listen(webPort, '127.0.0.1', () => {
  console.log(`ApprovaPlat: http://127.0.0.1:${webPort}`);
  console.log(`Backend: ${backendTls ? 'https' : 'http'}://127.0.0.1:${backendPort}`);
});
