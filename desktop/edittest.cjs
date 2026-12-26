// edittest.cjs — Test E2E tool "Sửa chữ" (chọn vùng bằng ô chữ nhật) trên DESKTOP.
// Kịch bản: mở fixture -> mode edit-text -> KÉO CHUỘT vẽ ô chụp '0123456789' ->
// Preview (engine đọc lại glyph trong ô) -> nhập chữ thay -> Apply -> kiểm file.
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

    const eng = await win.evaluate(() => window.__pdfEngine);
    check('window.__pdfEngine được tiêm (proxy app://engine, KHÔNG lộ token)', !!(eng && eng.url === 'app://engine' && !eng.token), JSON.stringify(eng || null).slice(0, 80));
    const health = await win.evaluate(async () => {
      try { return await (await fetch(window.__pdfEngine.url + '/health')).json(); }
      catch (e) { return { err: String(e) }; }
    });
    check('fetch /health từ renderer OK', health.status === 'ok', JSON.stringify(health).slice(0, 100));
    check('engine spawn (ENGINE_READY trong log main)', /ENGINE_READY/.test(log));

    // vào tool advanced -> mode edit-text
    await win.evaluate(() => { location.hash = '#advanced'; });
    await win.waitForSelector('.mode-btn[data-mode="edit-text"]', { timeout: 15000 });
    await win.click('.mode-btn[data-mode="edit-text"]');
    await win.waitForTimeout(600);

    // nạp file fixture
    const input = await win.$('#file-input');
    await input.setInputFiles(path.join(appDir, 'fixtures', 'edit-text-sample.pdf'));
    await win.waitForSelector('#et-canvas', { timeout: 20000 });
    console.log('file loaded, edit-text canvas rendered');
    await win.waitForTimeout(1200);   // đợi render trang

    // VẼ Ô bằng chuột thật trên canvas: chụp '0123456789'
    // PDF pt: bbox [131.65,170.72 → 195.25,182.35]; canvas scale 1.5 => px [197..293, 256..274]
    const canvas = await win.$('#et-canvas');
    const cb = await canvas.boundingBox();
    await win.mouse.move(cb.x + 190, cb.y + 248);
    await win.mouse.down();
    await win.mouse.move(cb.x + 300, cb.y + 280, { steps: 8 });
    await win.mouse.up();
    await win.waitForTimeout(300);
    check('vẽ ô -> danh sách ô hiện ra', (await win.$$eval('#et-boxlist .et-rep', els => els.length)) === 1);

    // PREVIEW: engine phải báo ĐÚNG nội dung glyph trong ô
    await win.click('#et-preview');
    await win.waitForFunction(() => {
      const b = document.getElementById('et-report');
      return b && b.innerText.includes('Bắt được');
    }, null, { timeout: 30000 });
    const rep = await win.$eval('#et-report', el => el.innerText);
    check('preview đọc lại đúng chữ trong ô', /0123456789/.test(rep) && /Helvetica|DejaVu/.test(rep),
          rep.replace(/\n/g, ' | ').slice(0, 160));

    // nhập chữ thay rồi APPLY
    await win.fill('.et-rep', '0987654321');
    await win.click('#et-apply');
    let saved = null;
    for (let i = 0; i < 40; i++) {
      await new Promise(r => setTimeout(r, 500));
      const f = fs.readdirSync(DL).filter(x => x.endsWith('.pdf'));
      if (f.length) { saved = path.join(DL, f[0]); break; }
    }
    check('file đã sửa được lưu (Save bridge desktop)', !!saved, saved || log.slice(-200));

    if (saved) {
      const out = await new Promise(res => {
        const p2 = spawn(PY, ['-c', `
import pymupdf as fitz,sys
d=fitz.open(sys.argv[1])
t=d[0].get_text(sort=True)
print("HAS_NEW" if "0987654321" in t else "NO_NEW")
print("HAS_OLD" if "0123456789" in t else "NO_OLD")
print("DONG_KHAC" if "TONG TIEN" in t.upper() else "MAT_DONG_KHAC")
`, saved], { stdio: ['ignore', 'pipe', 'pipe'] });
        let o = ''; p2.stdout.on('data', d => o += d); p2.stderr.on('data', d => o += d);
        p2.on('close', () => res(o));
      });
      check('chữ mới có trong file kết quả', out.includes('HAS_NEW'), out.trim().slice(0, 120));
      check('chữ cũ bị xóa sạch', out.includes('NO_OLD'));
      check('dòng khác không liên quan còn nguyên', out.includes('DONG_KHAC'));
    }

    // veto-path: ô chụp dòng Gilroy? fixture không có; kiểm UI hết ô -> error toast
    await win.evaluate(() => {
      document.getElementById('et-clear').click();
    });
    await win.click('#et-preview');
    await win.waitForTimeout(1500);
    const toast = await win.evaluate(() => [...document.querySelectorAll('.toast')].map(t => t.innerText).join(' | '));
    check('không có ô -> nhắc kéo ô, không gọi engine', /kéo.*ô|ít nhất/i.test(toast), toast.slice(0, 80));

    await browser.close();
  } finally {
    proc.kill('SIGKILL');
    try { fs.rmSync(udd, { recursive: true, force: true }); } catch {}
  }

  console.log('\n=== ' + (FAIL.length ? FAIL.length + ' FAIL: ' + FAIL.join('; ') : 'ALL PASS') + ' ===');
  process.exit(FAIL.length ? 1 : 0);
})();
