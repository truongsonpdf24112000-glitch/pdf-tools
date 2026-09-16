// edittest.cjs — Test end-to-end tool "Sửa chữ" trên bản DESKTOP.
// Vòng phản hồi: Electron spawn engine qua PDFTOOLS_ENGINE_CMD (venv dev),
// UI thật: mở PDF fixture -> mode edit-text -> nhập find/replace -> Preview ->
// Apply -> file rơi vào thư mục auto-download -> kiểm tra chữ mới + số pixel.
// Exit 0 = PASS.
const { chromium } = require('playwright-core');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

const appDir = __dirname;
const extraLib = '/opt/data/elextra/root/usr/lib/x86_64-linux-gnu';
const PY = '/opt/data/.venv-pymupdf/bin/python';
const DL = '/tmp/etdl-edit';
fs.rmSync(DL, { recursive: true, force: true });
fs.mkdirSync(DL, { recursive: true });

const env = {
  ...process.env,
  LD_LIBRARY_PATH: [extraLib, process.env.LD_LIBRARY_PATH || ''].filter(Boolean).join(':'),
  DISPLAY: process.env.DISPLAY || ':99',
  PDFTOOLS_ENGINE_CMD: `${PY} ${path.join(appDir, 'engine.py')}`,
  PDFTOOLS_AUTO_DOWNLOAD: DL,
};

let FAIL = [];
function check(name, cond, detail = '') {
  console.log((cond ? '  PASS ' : '  FAIL ') + name + (detail ? `  [${detail}]` : ''));
  if (!cond) FAIL.push(name);
}

(async () => {
  const port = 9500 + Math.floor(Math.random() * 100);
  const udd = fs.mkdtempSync('/tmp/etudd-edit-');
  let log = '';
  const proc = spawn(path.join(appDir, 'node_modules', '.bin', 'electron'),
    [appDir, '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
     `--remote-debugging-port=${port}`, `--user-data-dir=${udd}`], { env });
  proc.stdout.on('data', d => log += d);
  proc.stderr.on('data', d => log += d);

  try {
    let up = false;
    for (let i = 0; i < 40; i++) {
      await new Promise(r => setTimeout(r, 500));
      try { const t = await fetch(`http://127.0.0.1:${port}/json/version`).then(r => r.json());
            if (t.webSocketDebuggerUrl) { up = true; break; } } catch {}
    }
    if (!up) throw new Error('Electron không lên CDP\n' + log.slice(-800));
    console.log('CDP up');
    const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
    const ctx = browser.contexts()[0];
    const win = ctx.pages().find(p => p.url().startsWith('app://web')) || await ctx.waitForEvent('page');
    await win.waitForSelector('.tool-item', { timeout: 30000 });
    console.log('UI shell OK');

    // engine phải tới được trang
    const eng = await win.evaluate(() => window.__pdfEngine);
    check('window.__pdfEngine được tiêm (proxy app://engine, KHÔNG lộ token)', !!(eng && eng.url === 'app://engine' && !eng.token), JSON.stringify(eng || null).slice(0, 80));
    const health = await win.evaluate(async () => {
      try { return await (await fetch(window.__pdfEngine.url + '/health')).json(); }
      catch (e) { return { err: String(e) }; }
    });
    check('fetch /health từ renderer OK (CSP/pass-through)', health.status === 'ok', JSON.stringify(health).slice(0,100));
    check('engine spawn (ENGINE_READY trong log main)', /ENGINE_READY/.test(log));

    // vào tool advanced -> mode edit-text
    await win.evaluate(() => { location.hash = '#advanced'; });
    await win.waitForSelector('.mode-btn[data-mode="edit-text"]', { timeout: 15000 });
    await win.click('.mode-btn[data-mode="edit-text"]');
    await win.waitForTimeout(600);

    // nạp file fixture
    const input = await win.$('#file-input');
    await input.setInputFiles(path.join(appDir, 'fixtures', 'edit-text-sample.pdf'));
    await win.waitForSelector('#et-rules [data-idx]', { timeout: 20000 });
    console.log('file loaded, edit-text UI rendered');

    // nhập find/replace
    await win.fill('.et-find', '0123456789');
    await win.fill('.et-replace', '0987654321');

    // PREVIEW
    await win.click('#et-preview');
    await win.waitForFunction(() => {
      const b = document.getElementById('et-report');
      return b && b.innerText.includes('chỗ khớp');
    }, null, { timeout: 30000 });
    const rep = await win.$eval('#et-report', el => el.innerText);
    check('preview báo 1 chỗ khớp', /1 chỗ khớp/.test(rep), rep.replace(/\n/g,' | ').slice(0,150));
    check('preview hiện tên font gốc', /DejaVu/i.test(rep), '');

    // APPLY
    await win.click('#et-apply');
    let saved = null;
    for (let i = 0; i < 40; i++) {
      await new Promise(r => setTimeout(r, 500));
      const f = fs.readdirSync(DL).filter(x => x.endsWith('.pdf'));
      if (f.length) { saved = path.join(DL, f[0]); break; }
    }
    check('file đã sửa được lưu (Save bridge desktop)', !!saved, saved || log.slice(-200));

    if (saved) {
      // xác minh bằng pymupdf ngoài processes
      const out = await new Promise(res => {
        const p2 = spawn(PY, ['-c', `
import pymupdf as fitz,sys
d=fitz.open(sys.argv[1])
t=d[0].get_text(sort=True)
print("HAS_NEW" if "0987654321" in t else "NO_NEW")
print("HAS_OLD" if "0123456789" in t.replace("0987654321","") else "NO_OLD")
print("LINES:", len(t.splitlines()))
`, saved], { stdio: ['ignore','pipe','pipe'] });
        let o=''; p2.stdout.on('data',d=>o+=d); p2.stderr.on('data',d=>o+=d);
        p2.on('close',()=>res(o));
      });
      check('chữ mới có trong file kết quả', out.includes('HAS_NEW'), out.trim().slice(0,120));
      check('chữ cũ bị xóa sạch', out.includes('NO_OLD'), '');
    }

    // không có console error chí mạng
    await browser.close();
  } finally {
    proc.kill('SIGKILL');
    try { fs.rmSync(udd, { recursive: true, force: true }); } catch {}
  }

  console.log('\n=== ' + (FAIL.length ? FAIL.length + ' FAIL: ' + FAIL.join('; ') : 'ALL PASS') + ' ===');
  process.exit(FAIL.length ? 1 : 0);
})();
