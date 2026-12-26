// main.cjs — Electron main process cho PDF Tools Desktop
// Chiến lược:
//  - Web app (index.html, css/, js/) được phục vụ Y NGUYÊN qua custom scheme
//    `app://web/...` (privileged: secure + supportFetchAPI + stream) nên không
//    phải sửa source web.
//  - Mọi request CDN (unpkg, Google Fonts/gstatic) được chính handler này map
//    thẳng tới file local trong desktop/vendor & desktop/fonts → chạy offline 100%.
//  - googletagmanager (analytics) bị chặn.
//  - <a download>/createObjectURL → Save As dialog của Windows.
//  - Service worker (sw.js) trả 404 êm — desktop không cần PWA cache.

const { app, BrowserWindow, session, protocol, dialog, shell, ipcMain, Menu } = require('electron');
const path = require('path');
const fs = require('fs');

// scheme phải khai báo privileged TRƯỚC khi app ready
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'app',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      stream: true,
      corsEnabled: true,
    },
  },
]);

// ---- v6.0.7: hiệu năng — bật GPU rasterization + zero-copy cho compositor
// (an toàn với headless test vì smoke đã truyền --disable-gpu riêng) ----
app.commandLine.appendSwitch('enable-gpu-rasterization');
app.commandLine.appendSwitch('enable-zero-copy');
app.commandLine.appendSwitch('num-raster-threads', '4');

// ---- Đường dẫn tài nguyên ----
// packaged: resources/web (extraResources), vendor+fonts nằm trong asar (app path)
// dev:      repo gốc + desktop/
const WEB_ROOT = app.isPackaged
  ? path.join(process.resourcesPath, 'web')
  : path.join(__dirname, '..');
const ASSETS_DIR = __dirname; // vendor/, fonts/ nằm trong desktop/ (kể cả asar — fs đọc được)
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
  '.ico': 'image/x-icon',
};

function mimeFor(p) {
  return MIME[path.extname(p).toLowerCase()] || 'application/octet-stream';
}

// Giải mã URL request -> đường dẫn file local (hoặc null nếu chặn/404)
function resolveLocal(reqUrl) {
  let u;
  try { u = new URL(reqUrl); } catch { return null; }
  const host = u.hostname.toLowerCase();
  const pathname = decodeURIComponent(u.pathname || '/');

  if (host === 'desktop-shell') {
    // vỏ desktop (shell.css, shell.js, bg_ember.jpg) — không nằm trong repo web
    const rel = pathname.replace(/^\//, '') || 'shell.css';
    const p = path.normalize(path.join(ASSETS_DIR, 'shell', rel));
    if (!p.startsWith(path.normalize(path.join(ASSETS_DIR, 'shell')))) return { block: true };
    return { file: p };
  }

  if (host === 'web') {
    // PWA: chặn sw đăng ký + manifest (không có worker scope hợp lệ trên app://)
    if (/^\/(sw\.js|manifest\.json)$/.test(pathname)) return { block: true };
    const rel = pathname === '/' ? 'index.html' : pathname.replace(/^\//, '');
    const p = path.normalize(path.join(WEB_ROOT, rel));
    if (!p.startsWith(path.normalize(WEB_ROOT))) return { block: true };
    return { file: p, shell: rel === 'index.html' };
  }

  if (host === 'unpkg.com' || host === 'cdn.jsdelivr.net') {
    // /pdf-lib@1.17.1/dist/pdf-lib.min.js -> vendor/pdf-lib.min.js
    const file = path.basename(pathname);
    return { file: path.join(ASSETS_DIR, 'vendor', file) };
  }

  if (host === 'fonts.googleapis.com') {
    // CSS rewrite dùng URL relative -> trình duyệt resolve thành
    // https://fonts.googleapis.com/s/... ; đồng thời phục vụ cả /css2 gốc
    if (pathname.startsWith('/s/')) {
      const p = path.normalize(path.join(ASSETS_DIR, 'fonts', pathname.replace(/^\//, '')));
      if (!p.startsWith(path.normalize(path.join(ASSETS_DIR, 'fonts')))) return { block: true };
      return { file: p };
    }
    const name = pathname.replace(/^\//, '').replace(/\//g, '_') || 'css2';
    return { file: path.join(ASSETS_DIR, 'fonts', name + '.css') };
  }

  if (host === 'fonts.gstatic.com') {
    // /s/inter/v13/xxxx.woff2 -> fonts/s/inter/v13/xxxx.woff2
    const p = path.normalize(path.join(ASSETS_DIR, 'fonts', pathname.replace(/^\//, '')));
    if (!p.startsWith(path.normalize(path.join(ASSETS_DIR, 'fonts')))) return { block: true };
    return { file: p };
  }

  if (host === 'www.googletagmanager.com' || host === 'analytics.google.com' || host === 'google-analytics.com') {
    return { block: true };
  }

  return { block: true }; // mọi thứ khác: chặn (app offline không cần mạng)
}

// v6.1 shell: tiêm vỏ desktop (titlebar kính + nền Aerial + splash) vào index.html
// ngay tại chỗ phục vụ — repo web gốc KHÔNG đổi một dòng.
const SHELL_HEAD = [
  '<link rel="stylesheet" href="app://desktop-shell/shell.css">',
  '<script src="app://desktop-shell/shell.js"></script>',
].join('\n');

// ---- v6.2: engine sửa chữ (PyMuPDF) chạy local, offline 100% -------------
// Electron spawn tiến trình python/engine.exe -> nó in "ENGINE_READY <port>"
// rồi serve HTTP chỉ trên 127.0.0.1, kèm token chống app khác trên máy gọi vào.
let engineProc = null;
let engineInfo = null;        // { url, token } — bơm vào trang qua injectShell

function startEngine() {
  return new Promise((resolve) => {
    const { spawn } = require('child_process');
    const crypto = require('crypto');
    const token = crypto.randomBytes(16).toString('hex');

    let cmd, args;
    if (process.env.PDFTOOLS_ENGINE_CMD) {              // dev / test: trỏ thẳng venv python
      [cmd, ...args] = process.env.PDFTOOLS_ENGINE_CMD.split(' ');
    } else if (app.isPackaged) {                        // bản build: engine.exe ở resources
      cmd = path.join(process.resourcesPath,
        process.platform === 'win32' ? 'engine.exe' : 'engine');
      args = [];
    } else {                                            // dev không đặt env: python3 hệ thống
      cmd = 'python3';
      args = [path.join(__dirname, 'engine.py')];
    }
    args = args.concat(['--port', '0']);

    try {
      engineProc = spawn(cmd, args, {
        env: { ...process.env, PDFTOOLS_ENGINE_TOKEN: token },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: true,
      });
    } catch (e) {
      console.error('ENGINE-SPAWN-FAIL', e);
      return resolve(false);
    }

    let settled = false;
    const done = (ok) => { if (!settled) { settled = true; resolve(ok); } };
    const timer = setTimeout(() => {              // engine không lên -> app vẫn chạy
      console.error('ENGINE: không sẵn sàng sau 10s (tool Sửa chữ sẽ báo lỗi rõ)');
      done(false);
    }, 10000);

    engineProc.stdout.on('data', (buf) => {
      const line = buf.toString();
      const m = line.match(/ENGINE_READY\s+(\d+)/);
      if (m) {
        clearTimeout(timer);
        engineInfo = { url: `http://127.0.0.1:${m[1]}`, token };
        console.log('ENGINE_READY port=' + m[1]);
        done(true);
      }
    });
    engineProc.stderr.on('data', (b) => console.error('ENGINE-ERR:', b.toString().slice(0, 300)));
    engineProc.on('exit', (code) => {
      clearTimeout(timer);            // không báo "không sẵn sàng sau 10s" khi đã exit sớm
      engineInfo = null; engineProc = null;
      console.log('ENGINE exit code=' + code);
      done(false);
    });
  });
}

function stopEngine() {
  try {
    if (engineProc && process.platform === 'win32') {
      // PyInstaller --onefile = 2 tiến trình; kill() chỉ diệt bootloader
      require('child_process').spawnSync('taskkill', ['/pid', String(engineProc.pid), '/t', '/f'], { windowsHide: true });
    } else if (engineProc) engineProc.kill();
  } catch { /* noop */ }
  engineProc = null;
}

function engineTag() {
  // Renderer KHÔNG thấy URL/token thật: mọi request đi qua app://engine/* và
  // main process thêm token + forward sang 127.0.0.1. Trang app://web là secure
  // context nên fetch thẳng http://127.0.0.1 sẽ bị Chromium chặn (mixed content).
  const ok = !!(engineInfo || engineProc);   // đang khởi động chậm vẫn là desktop
  return '<script>window.__pdfEngine=' + (ok ? JSON.stringify({ url: 'app://engine', desktop: true }) : 'null') + ';</script>';
}

function injectShell(html) {
  const inject = SHELL_HEAD + '\n' + engineTag();
  if (/<\/head>/i.test(html)) return html.replace(/<\/head>/i, inject + '\n</head>');
  return inject + '\n' + html;
}

function serve() {
  const handler = async (request) => {
    // --- app://engine/* -> forward tới engine PyMuPDF cục bộ (chỉ 127.0.0.1) ---
    let ehost = '';
    try { const u = new URL(request.url); if (u.protocol === 'app:') ehost = u.hostname.toLowerCase(); } catch {}
    if (ehost === 'engine') {
      if (!engineInfo) return new Response(JSON.stringify({ error: 'Engine đang khởi động, thử lại sau giây nữa.' }),
        { status: 503, headers: { 'Content-Type': 'application/json' } });
      try {
        const target = engineInfo.url + request.url.replace(/^app:\/\/engine/, '') || '/health';
        const init = { method: request.method, headers: { 'X-PDFTools-Token': engineInfo.token } };
        if (request.method !== 'GET' && request.method !== 'HEAD') {
          // KHÔNG pipe request.body: stream của protocol handler chỉ đọc 1 lần,
          // fetch() throw giữa chừng -> 502. Đệm thành ArrayBuffer rồi gửi (≤50MB).
          const ab = await request.arrayBuffer();
          init.body = Buffer.from(ab);
          const ct = request.headers.get('Content-Type');
          if (ct) init.headers['Content-Type'] = ct;
        }
        const upstream = await fetch(target, init);
        const buf = Buffer.from(await upstream.arrayBuffer());
        return new Response(buf, {
          status: upstream.status,
          headers: {
            'Content-Type': upstream.headers.get('Content-Type') || 'application/octet-stream',
            'Content-Disposition': upstream.headers.get('Content-Disposition') || '',
            'Access-Control-Allow-Origin': '*',
          },
        });
      } catch (e) {
        console.error('ENGINE-PROXY-FAIL', e && e.message);
        return new Response(JSON.stringify({ error: 'Không kết nối được engine sửa chữ.' }),
          { status: 502, headers: { 'Content-Type': 'application/json' } });
      }
    }

    const r = resolveLocal(request.url);
    if (!r || r.block) {
      return new Response('', { status: 404 });
    }
    try {
      if (r.shell) {
        const html = await fs.promises.readFile(r.file, 'utf8');
        return new Response(injectShell(html), {
          status: 200,
          headers: {
            'Content-Type': mimeFor(r.file),
            'Access-Control-Allow-Origin': '*',
            'Cache-Control': 'no-cache',
          },
        });
      }
      const buf = await fs.promises.readFile(r.file);
      return new Response(buf, {
        status: 200,
        headers: {
          'Content-Type': mimeFor(r.file),
          'Access-Control-Allow-Origin': '*',
          'Cache-Control': 'no-cache',
        },
      });
    } catch {
      return new Response('Not found', { status: 404 });
    }
  };
  protocol.handle('app', handler);
  // CDN trong index.html là https:// — không chặn scheme này thì vendor/fonts
  // không bao giờ được dùng và bản "offline" vẫn tải từ mạng.
  protocol.handle('https', handler);
}

function buildMenu(win) {
  // Menu native Windows: Tệp / Xem / Trợ giúp (ẩn bằng autoHideMenuBar, Alt để hiện)
  const template = [
    {
      label: 'Tệp',
      submenu: [
        {
          label: 'Mở file PDF…', accelerator: 'CmdOrCtrl+O', click: () => {
            win.webContents.executeJavaScript("(function(){var i=document.getElementById('home-file-input')||document.getElementById('file-input');if(i)i.click();})()");
          },
        },
        {
          label: 'Lưu / Tải kết quả', accelerator: 'CmdOrCtrl+S', click: () => {
            win.webContents.executeJavaScript("(function(){var b=document.getElementById('btn-action');if(b&&!b.disabled)b.click();})()");
          },
        },
        { type: 'separator' },
        { label: 'Đóng', role: 'quit' },
      ],
    },
    {
      label: 'Xem',
      submenu: [
        { label: 'Reload', role: 'reload' },
        { label: 'Phóng to / thu nhỏ', accelerator: 'CmdOrCtrl+Plus', click: () => { win.webContents.setZoomLevel(win.webContents.getZoomLevel() + 0.5); } },
        { label: 'Zoom mặc định', accelerator: 'CmdOrCtrl+0', click: () => { win.webContents.setZoomLevel(0); } },
        { label: 'Toàn màn hình', accelerator: 'F11', click: () => { win.setFullScreen(!win.isFullScreen()); } },
        { type: 'separator' },
        { label: 'Công cụ cho nhà phát triển', role: 'toggleDevTools' },
      ],
    },
    {
      label: 'Trợ giúp',
      submenu: [
        {
          label: 'Giới thiệu PDF Tools',
          click: () => dialog.showMessageBox(win, {
            type: 'info', title: 'PDF Tools Desktop', buttons: ['OK'],
            message: 'PDF Tools — 26 công cụ xử lý PDF offline',
            detail: 'File của bạn không bao giờ rời khỏi máy.\nMIT License · v6.2',
          }),
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 600,
    backgroundColor: '#0b1020',
    autoHideMenuBar: true,
    title: 'PDF Tools',
    // v6.1: vỏ desktop tự vẽ titlebar (shell.css/js) — ẩn thanh tiêu đề,
    // giữ viền resize + bo góc Win11 (titleBarStyle:'hidden' trên Windows)
    titleBarStyle: 'hidden',
    icon: path.join(__dirname, 'build', 'icon.png'),
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false,
      preload: path.join(__dirname, 'preload.cjs'),
    },
  });

  win.loadURL('app://web/index.html');
  buildMenu(win);
  win.webContents.on('render-process-gone', (e, details) => {
    console.log('RENDERER-GONE:', JSON.stringify(details));
  });
  win.webContents.on('console-message', (e, level, message, line, source) => {
    if (process.env.PDFTOOLS_LOG_CONSOLE) console.log('RCONSOLE:', message.slice(0, 300));
  });
  win.webContents.setWindowOpenHandler(({ url: target }) => {
    if (/^https?:/.test(target)) shell.openExternal(target);
    return { action: 'deny' };
  });
  return win;
}

app.whenReady().then(async () => {
  serve();
  await startEngine();       // engine sửa chữ: fail thì app vẫn chạy, tool tự báo rõ

  const ses = session.defaultSession;

  // v6.1 IPC: nút min/max/close trên titlebar tự vẽ + mở menu native
  ipcMain.handle('dt-win', (evt, action) => {
    const win = BrowserWindow.fromWebContents(evt.sender) || BrowserWindow.getAllWindows()[0];
    if (!win) return false;
    if (action === 'min') win.minimize();
    else if (action === 'max') {
      if (win.isMaximized()) win.unmaximize(); else win.maximize();
    } else if (action === 'close') win.close();
    return win.isMaximized();
  });
  ipcMain.handle('dt-maximized', (evt) => {
    const win = BrowserWindow.fromWebContents(evt.sender);
    return win ? win.isMaximized() : false;
  });
  ipcMain.handle('dt-menu', (evt) => {
    const win = BrowserWindow.fromWebContents(evt.sender) || BrowserWindow.getAllWindows()[0];
    if (!win) return false;
    // autoHideMenuBar: Alt mới hiện. Toggle menu bar native (tự ẩn khi click ngoài)
    win.setMenuBarVisibility(!win.isMenuBarVisible());
    return true;
  });

  // IPC từ preload: web app bấm <a download> blob/data -> Save As & ghi file
  ipcMain.handle('desktop-save', async (evt, name, arrayBuf) => {
    const win = BrowserWindow.fromWebContents(evt.sender) || BrowserWindow.getAllWindows()[0];
    const safeName = path.basename(String(name || 'download.bin'));
    const defaultPath = path.join(app.getPath('downloads'), safeName);

    // Test hook: tự lưu không hỏi
    if (process.env.PDFTOOLS_AUTO_DOWNLOAD) {
      const dir = process.env.PDFTOOLS_AUTO_DOWNLOAD;
      fs.mkdirSync(dir, { recursive: true });
      const p = path.join(dir, safeName);
      await fs.promises.writeFile(p, Buffer.from(arrayBuf));
      console.log('SAVED:' + p);
      return { saved: true, path: p };
    }

    const { canceled, filePath } = await dialog.showSaveDialog(win, {
      title: 'Lưu file', defaultPath,
      filters: [{ name: 'PDF', extensions: ['pdf'] }, { name: 'Tất cả', extensions: ['*'] }],
    });
    if (canceled || !filePath) return { saved: false };
    await fs.promises.writeFile(filePath, Buffer.from(arrayBuf));
    shell.showItemInFolder(filePath);
    return { saved: true, path: filePath };
  });

  // "Download" của web app -> Save As dialog
  ses.on('will-download', (event, item) => {
    console.log('DOWNLOAD-EVENT:', item.getURL(), item.getFilename());
    event.preventDefault();
    const win = BrowserWindow.getFocusedWindow() || BrowserWindow.getAllWindows()[0];
    const defaultPath = path.join(app.getPath('downloads'), item.getFilename());

    // Test hook: tự lưu không hỏi (chỉ khi env đặt chủ đích)
    if (process.env.PDFTOOLS_AUTO_DOWNLOAD) {
      const dir = process.env.PDFTOOLS_AUTO_DOWNLOAD;
      fs.mkdirSync(dir, { recursive: true });
      const p = path.join(dir, item.getFilename());
      item.setSavePath(p);
      item.once('done', (e, state) => {
        if (state === 'completed') console.log('SAVED:' + p);
        else console.log('DL-FAIL:' + state);
      });
      item.resume();
      return;
    }

    dialog.showSaveDialog(win, { title: 'Lưu file', defaultPath }).then(({ canceled, filePath }) => {
      if (!canceled && filePath) {
        item.setSavePath(filePath);
        item.once('done', (e, state) => {
          if (state === 'completed') shell.showItemInFolder(filePath);
        });
        item.resume();
      } else {
        item.cancel();
      }
    });
  });

  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  stopEngine();
  if (process.platform !== 'darwin') app.quit();
});
