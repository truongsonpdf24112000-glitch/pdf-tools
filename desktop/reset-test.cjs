// reset-test.cjs — E2E cho tính năng v6.0.8 "✕ Xóa file / bắt đầu lại"
// Kịch bản: open file -> bấm ✕ Xóa file -> verify zone trở lại kéo thả,
// state sạch -> mở file KHÁC ngay -> verify render đúng file mới.
// Thêm: Esc từ tool khác (advanced) cũng phải xóa file.
const { chromium } = require('playwright-core');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');

const appDir = __dirname;
const extraLib = '/opt/data/elextra/root/usr/lib/x86_64-linux-gnu';
const env = {
  ...process.env,
  LD_LIBRARY_PATH: [extraLib, process.env.LD_LIBRARY_PATH || ''].filter(Boolean).join(':'),
  DISPLAY: process.env.DISPLAY || ':99',
};

function getJson(port, p) {
  return fetch(`http://127.0.0.1:${port}${p}`).then(r => r.json());
}

let proc = null;
let outLog = '';

(async () => {
  const port = 9400 + Math.floor(Math.random() * 100);
  const udd = fs.mkdtempSync('/tmp/rtudd-');
  let ok = false;
  outLog = '';
  proc = spawn(path.join(appDir, 'node_modules', '.bin', 'electron'),
    [appDir, '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage', `--remote-debugging-port=${port}`, `--user-data-dir=${udd}`],
    { env });
  proc.stdout.on('data', d => outLog += d.toString());
  proc.stderr.on('data', d => outLog += d.toString());

  for (let i = 0; i < 40; i++) {
    await new Promise(r => setTimeout(r, 500));
    try { const t = await getJson(port, '/json/version'); if (t.webSocketDebuggerUrl) { ok = true; break; } } catch {}
  }
  if (!ok) throw new Error('Electron không lên CDP endpoint');
  console.log('CDP up');

  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
  const ctx = browser.contexts()[0];
  const win = ctx.pages().find(p => p.url().startsWith('app://web')) || await ctx.waitForEvent('page');
  await win.waitForSelector('.tool-item', { timeout: 30000 });
  console.log('UI shell OK');

  // Tới tool edit
  await win.evaluate(() => {
    const items = [...document.querySelectorAll('.tool-item')];
    const t = items.find(el => /chỉnh sửa/i.test(el.textContent));
    if (t) t.click();
  });
  await win.waitForTimeout(1200);

  // 1. Mở file 6 trang
  const input = await win.$('#file-input');
  await input.setInputFiles(path.join(appDir, '..', 'test-6pages.pdf'));
  await win.waitForFunction(() => {
    const g = document.getElementById('thumbnail-grid');
    return g && g.querySelectorAll(".thumbnail-card").length >= 6;
  }, null, { timeout: 45000 });
  console.log('STEP1: file 6 trang render OK');

  // verify nút xóa tồn tại
  const hasReset = await win.$('#reset-file-btn');
  if (!hasReset) throw new Error('Không thấy nút #reset-file-btn sau khi load file');
  console.log('STEP2: nút ✕ Xóa file hiển thị OK');

  // 2. Bấm ✕ Xóa file (click qua evaluate — tránh actionability check của zone cha)
  const clicked = await win.evaluate(() => {
    const b = document.getElementById('reset-file-btn');
    if (!b) return false;
    b.click();
    return true;
  });
  if (!clicked) throw new Error('Không bấm được #reset-file-btn');
  await win.waitForFunction(() => {
    const zone = document.getElementById('upload-zone');
    return zone && !zone.classList.contains('compact') && !document.getElementById('reset-file-btn')
      && document.getElementById('results-area')?.style.display === 'none';
  }, null, { timeout: 8000 });
  console.log('STEP3: sau xóa — zone về kéo thả, results ẩn OK');

  // verify state sạch trong JS
  const state = await win.evaluate(() => {
    const g = document.getElementById('thumbnail-grid');
    return {
      cards: g ? g.querySelectorAll(".thumbnail-card").length : 0,
      hasDocText: !!document.querySelector('.upload-text'),
    };
  });
  if (state.cards !== 0) throw new Error('Thumbnail cũ chưa bị gỡ: ' + state.cards);
  console.log('STEP4: DOM không còn card cũ');

  // 3. Mở file KHÁC ngay — phải render đúng file mới
  const input2 = await win.$('#file-input');
  await input2.setInputFiles(path.join(appDir, '..', 'test-3pages-b.pdf'));
  await win.waitForFunction(() => {
    const g = document.getElementById('thumbnail-grid');
    return g && g.querySelectorAll(".thumbnail-card").length === 3;
  }, null, { timeout: 45000 });
  const name = await win.evaluate(() => document.querySelector('.upload-text h3')?.textContent);
  if (!/3pages/.test(name || '')) throw new Error('Tên file sai sau reset: ' + name);
  console.log('STEP5: file mới (3 trang) mở ngay sau reset OK —', name);

  // 4. Esc khi đang ở tool có file -> về home,Esc lần nữa mở lại tool phải trống
  await win.keyboard.press('Escape');
  await win.waitForFunction(() => !!document.getElementById('home-upload-zone'), null, { timeout: 5000 });
  // quay lại edit — state phải đã bị quét (0 card, không compact)
  await win.evaluate(() => document.querySelector('.tool-item[data-tool="edit"]').click());
  await win.waitForTimeout(800);
  const afterEsc = await win.evaluate(() => ({
    zoneCompact: document.getElementById('upload-zone')?.classList.contains('compact'),
    cards: document.querySelectorAll('#thumbnail-grid .thumbnail-card').length,
  }));
  if (afterEsc.zoneCompact || afterEsc.cards > 0) {
    throw new Error('Esc không xóa file: ' + JSON.stringify(afterEsc));
  }
  console.log('STEP6: Esc về home + xóa file OK');

  await browser.close().catch(() => {});
  proc.kill();
  console.log('RESET-TEST PASS');
})().catch(e => {
  console.error('RESET-TEST FAIL:', e.message);
  try { proc && proc.kill(); } catch {}
  console.log('--- electron log tail ---\n' + outLog.slice(-1200));
  process.exit(1);
});
