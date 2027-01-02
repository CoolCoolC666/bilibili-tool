// @ts-check
// B站信息抓取工具 Mini App：Node 入口只做壳——拉起本机 Python Flask 后端（随机内部端口），
// 在宿主分配的端口上做反向代理（含 SSE 流式响应）。
import { spawn, spawnSync } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { createServer, request as httpRequest } from 'node:http';
import { createServer as createNetServer } from 'node:net';
import { join } from 'node:path';

const PY_IMPORT_CHECK = 'import flask, requests, openpyxl';

/**
 * @param {any} context
 */
export async function start(context) {
  const backendDir = join(context.pluginRoot, 'miniapp', 'node', 'backend');
  mkdirSync(context.dataDir, { recursive: true });
  const [cmd, preArgs] = findPython(context);
  const port = await freePort();
  const child = spawn(cmd, [...preArgs, 'run_web.py', '--host', '127.0.0.1', '--port', String(port)], {
    cwd: backendDir,
    env: {
      ...process.env,
      BILIBILI_DATA_DIR: context.dataDir,
      PYTHONIOENCODING: 'utf-8',
      PYTHONDONTWRITEBYTECODE: '1',
    },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stderrTail = '';
  child.stderr?.on('data', (chunk) => {
    stderrTail = (stderrTail + chunk.toString()).slice(-2000);
  });
  child.stdout?.resume?.();
  let exited = false;
  child.once('exit', () => {
    exited = true;
  });
  child.once('error', (err) => {
    stderrTail += '\n' + String(err && err.message || err);
  });

  await waitReady(port, () => exited, () => stderrTail, context);

  const server = createServer((req, res) => proxy(req, res, port));
  server.requestTimeout = 0; // 长任务 SSE 可能持续很久，不设整请求超时
  await listen(server, context.listen.host, context.listen.port);
  context.logger.info('bilibili_fetcher.started', { runtime: 'python' });

  let disposed = false;
  const dispose = async () => {
    if (disposed) return;
    disposed = true;
    context.signal.removeEventListener('abort', onAbort);
    if (typeof server.closeAllConnections === 'function') server.closeAllConnections();
    await closeServer(server).catch(() => {});
    await stopChild(child);
  };
  const onAbort = () => {
    void dispose();
  };
  context.signal.addEventListener('abort', onAbort, { once: true });
  if (context.signal.aborted) await dispose();
  return { dispose };
}

function findPython(context) {
  const candidates = [];
  if (process.env.BILIBILI_PYTHON) candidates.push([process.env.BILIBILI_PYTHON, []]);
  if (process.platform === 'win32') {
    candidates.push(['py', ['-3']], ['python', []], ['python3', []]);
  } else {
    candidates.push(['python3', []], ['python', []]);
  }
  for (const [cmd, pre] of candidates) {
    const r = spawnSync(cmd, [...pre, '-c', PY_IMPORT_CHECK], { windowsHide: true, timeout: 20000, stdio: 'ignore' });
    if (!r.error && r.status === 0) return [cmd, pre];
  }
  context.logger.error('bilibili_fetcher.python_missing');
  throw new Error('找不到可用的 Python 3（需要 flask / requests / openpyxl），可设环境变量 BILIBILI_PYTHON 指定解释器');
}

function freePort() {
  return new Promise((resolve, reject) => {
    const s = createNetServer();
    s.once('error', reject);
    s.listen(0, '127.0.0.1', () => {
      const addr = s.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      s.close(() => resolve(port));
    });
  });
}

function waitReady(port, hasExited, tail, context) {
  const deadline = Date.now() + 30000;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      if (hasExited()) {
        reject(new Error('Python 后端提前退出：' + tail()));
        return;
      }
      if (Date.now() > deadline) {
        context.logger.error('bilibili_fetcher.backend_timeout');
        reject(new Error('Python 后端启动超时：' + tail()));
        return;
      }
      const req = httpRequest({ host: '127.0.0.1', port, path: '/', method: 'GET', timeout: 1500 }, (res) => {
        res.resume();
        if (res.statusCode && res.statusCode < 500) resolve();
        else setTimeout(attempt, 200);
      });
      req.on('timeout', () => req.destroy());
      req.on('error', () => setTimeout(attempt, 200));
      req.end();
    };
    attempt();
  });
}

function proxy(req, res, upstreamPort) {
  const headers = { ...req.headers, host: '127.0.0.1:' + upstreamPort };
  delete headers['accept-encoding'];
  const upReq = httpRequest(
    { host: '127.0.0.1', port: upstreamPort, method: req.method, path: req.url || '/', headers },
    (upRes) => {
      const respHeaders = { ...upRes.headers };
      delete respHeaders.connection;
      delete respHeaders['keep-alive'];
      delete respHeaders['transfer-encoding'];
      res.writeHead(upRes.statusCode || 502, respHeaders);
      res.flushHeaders();
      upRes.pipe(res);
    }
  );
  upReq.on('error', () => {
    if (!res.headersSent) {
      res.writeHead(502, { 'content-type': 'application/json; charset=utf-8' });
      res.end(JSON.stringify({ error: 'backend_unavailable', message: 'B站信息抓取后端未就绪' }));
    } else {
      res.destroy();
    }
  });
  req.on('aborted', () => upReq.destroy());
  res.on('close', () => upReq.destroy()); // SSE 等长连接被客户端/宿主断开时释放上游
  req.pipe(upReq);
}

function listen(server, host, port) {
  return new Promise((resolve, reject) => {
    const onError = (error) => reject(error);
    server.once('error', onError);
    server.listen(port, host, () => {
      server.off('error', onError);
      resolve();
    });
  });
}

function closeServer(server) {
  return new Promise((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()));
  });
}

function stopChild(child) {
  return new Promise((resolve) => {
    if (child.exitCode !== null || child.killed) {
      resolve();
      return;
    }
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL'); } catch { /* ignore */ }
      resolve();
    }, 1200);
    child.once('exit', () => {
      clearTimeout(timer);
      resolve();
    });
    try { child.kill(); } catch { /* ignore */ }
  });
}
