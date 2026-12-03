/**
 * cadence-post WebGL2 GPU 帧批处理驱动器（Node.js + 原生 CDP WebSocket）
 *
 * 防坑设计：
 *   1. 动态空闲端口：HTTP 服务 (127.0.0.1:0) 与 CDP 调试端口均为本机动态分配，禁止硬编码固定端口。
 *   2. 独立用户目录：强制使用调用方传入的独立 --user-data-dir，支持多进程并发安全。
 *   3. 5 位零填充帧路径 + 二进制 Blob POST 回传，兼容长视频 (>9999 帧) 与零 base64 膨胀。
 *   4. 严格清理：finally 块关闭 ws、HTTP 服务并强杀 Chrome 进程树，绝不残留僵尸进程。
 */

import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import path from 'node:path';
import { spawn, execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function pad5(idx) {
  return String(idx).padStart(5, '0');
}

function parseArgs(argv) {
  let configPath = '';
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--config' && i + 1 < argv.length) {
      configPath = argv[i + 1];
      i++;
    }
  }
  if (!configPath) {
    throw new Error('缺少 --config <json_path> 参数');
  }
  return JSON.parse(fs.readFileSync(configPath, 'utf8'));
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      srv.close((err) => {
        if (err) reject(err);
        else resolve(port);
      });
    });
  });
}

function buildHtmlPage() {
  return `<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>cadence-post WebGL2 GPU</title></head>
<body style="margin:0;background:#000;">
<script src="/postfx_gl.js"></script>
<script>
window.__pad5 = function (n) { return String(n).padStart(5, '0'); };
window.__runPostFx = async function (cfg) {
  window.PostFxDefaults = cfg.defaults || {};
  if (!window.PostFxGL || typeof window.PostFxGL.create !== 'function') {
    throw new Error('PostFxGL 未加载');
  }
  const fx = window.PostFxGL.create(cfg.width, cfg.height, cfg.stages || []);
  if (!fx) {
    throw new Error('WebGL2 上下文初始化失败或无有效 stage');
  }
  const srcCanvas = document.createElement('canvas');
  srcCanvas.width = cfg.width;
  srcCanvas.height = cfg.height;
  const ctx = srcCanvas.getContext('2d', { willReadFrequently: false });

  const loadFrame = async (idx) => {
    const resp = await fetch('/in/' + window.__pad5(idx) + '.png');
    if (!resp.ok) throw new Error('读取输入帧失败: ' + idx);
    const blob = await resp.blob();
    return await createImageBitmap(blob);
  };

  let nextBmpPromise = cfg.nFrames > 0 ? loadFrame(0) : null;
  for (let i = 0; i < cfg.nFrames; i++) {
    const bmp = await nextBmpPromise;
    nextBmpPromise = (i + 1 < cfg.nFrames) ? loadFrame(i + 1) : null;

    ctx.clearRect(0, 0, cfg.width, cfg.height);
    ctx.drawImage(bmp, 0, 0, cfg.width, cfg.height);
    if (typeof bmp.close === 'function') bmp.close();

    const outCanvas = fx.applyFrame(srcCanvas, i);
    const outBlob = await new Promise((resolve, reject) => {
      outCanvas.toBlob((b) => (b ? resolve(b) : reject(new Error('toBlob 返回空'))), 'image/png');
    });
    const putResp = await fetch('/put?i=' + i, {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: outBlob
    });
    if (!putResp.ok) {
      throw new Error('回传输出帧失败: ' + i + ' status=' + putResp.status);
    }
  }
  return fx.summary();
};
</script>
</body>
</html>`;
}

function startHttpServer(cfg, postfxGlSource) {
  const html = buildHtmlPage();
  const server = http.createServer((req, res) => {
    const u = new URL(req.url || '/', 'http://127.0.0.1');
    if (req.method === 'GET' && u.pathname === '/') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(html);
      return;
    }
    if (req.method === 'GET' && u.pathname === '/postfx_gl.js') {
      res.writeHead(200, { 'Content-Type': 'application/javascript; charset=utf-8' });
      res.end(postfxGlSource);
      return;
    }
    if (req.method === 'GET' && u.pathname.startsWith('/in/')) {
      const name = path.basename(u.pathname);
      const filePath = path.join(cfg.inDir, name);
      if (!fs.existsSync(filePath)) {
        res.writeHead(404);
        res.end('Not found');
        return;
      }
      res.writeHead(200, { 'Content-Type': 'image/png' });
      fs.createReadStream(filePath).pipe(res);
      return;
    }
    if (req.method === 'POST' && u.pathname === '/put') {
      const idx = Number(u.searchParams.get('i'));
      if (!Number.isInteger(idx) || idx < 0 || idx >= cfg.nFrames) {
        res.writeHead(400);
        res.end('Invalid frame index');
        return;
      }
      const chunks = [];
      req.on('data', (c) => chunks.push(c));
      req.on('end', () => {
        try {
          const buf = Buffer.concat(chunks);
          const outFile = path.join(cfg.outDir, `${pad5(idx)}.png`);
          fs.writeFileSync(outFile, buf);
          res.writeHead(200, { 'Content-Type': 'text/plain' });
          res.end('ok');
        } catch (err) {
          res.writeHead(500);
          res.end(String(err));
        }
      });
      return;
    }
    res.writeHead(404);
    res.end('Not found');
  });

  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, port: addr.port });
    });
  });
}

async function waitForPageTarget(cdpPort, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const resp = await fetch(`http://127.0.0.1:${cdpPort}/json/list`);
      if (resp.ok) {
        const list = await resp.json();
        const page = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
        if (page) return page.webSocketDebuggerUrl;
      }
    } catch {
      // Chrome 仍在启动中
    }
    await new Promise((r) => setTimeout(r, 120));
  }
  throw new Error(`等待 Chrome CDP 调试端口就绪超时 (${timeoutMs}ms)`);
}

function createCdpClient(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let nextId = 1;
    const pending = new Map();

    ws.addEventListener('open', () => {
      resolve({
        call(method, params = {}) {
          const id = nextId++;
          return new Promise((res, rej) => {
            pending.set(id, { res, rej });
            ws.send(JSON.stringify({ id, method, params }));
          });
        },
        close() {
          try {
            ws.close();
          } catch {
            // ignore
          }
        }
      });
    });

    ws.addEventListener('message', (ev) => {
      let msg;
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) {
          rej(new Error(msg.error.message || JSON.stringify(msg.error)));
        } else {
          res(msg.result);
        }
      }
    });

    ws.addEventListener('error', (err) => {
      reject(new Error(`CDP WebSocket 错误: ${err?.message || 'unknown'}`));
    });
  });
}

function killChromeTree(proc) {
  if (!proc || proc.killed || !proc.pid) return;
  try {
    if (process.platform === 'win32') {
      execFileSync('taskkill', ['/T', '/F', '/PID', String(proc.pid)], { stdio: 'ignore' });
    } else {
      proc.kill('SIGKILL');
    }
  } catch {
    try {
      proc.kill('SIGKILL');
    } catch {
      // ignore
    }
  }
}

async function main() {
  const tStart = performance.now();
  const cfg = parseArgs(process.argv.slice(2));
  fs.mkdirSync(cfg.outDir, { recursive: true });
  fs.mkdirSync(cfg.profileDir, { recursive: true });

  const postfxGlPath = path.join(__dirname, 'postfx_gl.js');
  const postfxGlSource = fs.readFileSync(postfxGlPath, 'utf8');

  const { server, port: httpPort } = await startHttpServer(cfg, postfxGlSource);
  const cdpPort = await getFreePort();

  let chromeProc = null;
  let cdp = null;
  try {
    const chromeArgs = [
      '--headless=new',
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${cfg.profileDir}`,
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-background-networking',
      '--disable-sync',
      '--metrics-recording-only',
      '--use-gl=angle',
      '--use-angle=d3d11',
      '--enable-webgl',
      '--ignore-gpu-blocklist',
      '--autoplay-policy=no-user-gesture-required',
      `http://127.0.0.1:${httpPort}/`
    ];
    chromeProc = spawn(cfg.chromePath, chromeArgs, {
      stdio: 'ignore',
      windowsHide: true
    });

    const wsUrl = await waitForPageTarget(cdpPort, 25000);
    cdp = await createCdpClient(wsUrl);

    // 轮询等待页面内 PostFxGL 与 __runPostFx 注册完毕
    for (let retry = 0; retry < 50; retry++) {
      const check = await cdp.call('Runtime.evaluate', {
        expression: 'Boolean(window.PostFxGL && window.__runPostFx)',
        returnByValue: true
      });
      if (check?.result?.value === true) break;
      await new Promise((r) => setTimeout(r, 60));
    }

    const payload = {
      width: cfg.width,
      height: cfg.height,
      nFrames: cfg.nFrames,
      stages: cfg.stages,
      defaults: cfg.defaults || {}
    };

    const evalRes = await cdp.call('Runtime.evaluate', {
      expression: `window.__runPostFx(${JSON.stringify(payload)})`,
      awaitPromise: true,
      returnByValue: true
    });

    if (evalRes?.exceptionDetails) {
      const errTxt =
        evalRes.exceptionDetails.exception?.description ||
        evalRes.exceptionDetails.text ||
        'WebGL2 执行异常';
      throw new Error(errTxt);
    }

    const summary = evalRes?.result?.value || {};
    const totalMs = Math.round((performance.now() - tStart) * 100) / 100;
    const report = {
      ok: true,
      backend: 'webgl2_gpu',
      httpPort,
      cdpPort,
      nFrames: cfg.nFrames,
      totalMs,
      summary
    };
    if (cfg.reportPath) {
      fs.writeFileSync(cfg.reportPath, JSON.stringify(report, null, 2), 'utf8');
    }
    process.stdout.write(JSON.stringify(report) + '\n');
  } finally {
    if (cdp) cdp.close();
    killChromeTree(chromeProc);
    await new Promise((r) => server.close(() => r()));
  }
}

main().catch((err) => {
  process.stderr.write((err && err.stack) ? err.stack : String(err));
  process.stderr.write('\n');
  process.exit(1);
});
