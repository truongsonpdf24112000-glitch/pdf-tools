// shell-test.cjs — Test cho DESKTOP SHELL (V4 Aerial Deck) — không đụng code tool.
// Vòng phản hồi RED→GREEN: assert main process tiêm vỏ (titlebar + nền Aerial + splash)
// vào app://web/index.html, bridge window-op + drag-drop + file tape hoạt động.
// Chạy: node shell-test.cjs   (OFFLINE=1 để test offline qua proxy sink)
// Exit 0 = PASS, 1 = FAIL.
const { _electron: electron } = require('playwright-core');
const path = require('path');

(async () => {
  const appDir = __dirname;
  const electronBin = process.env.ELECTRON_BIN ||
    path.join(appDir, 'node_modules', '.bin', 'electron');
  const extraLib = '/opt/data/elextra/root/usr/lib/x86_64-linux-gnu';
  const offline = process.env.OFFLINE === '1';
  const extraArgs = offline ? ['--proxy-server=http=127.0.0.1:9;https=127.0.0.1:9'] : [];

  const app = await electron.launch({
    executablePath: electronBin,
    args: [appDir, '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage', ...extraArgs],
    env: {
      ...process.env,
      DISPLAY: process.env.DISPLAY || ':99',
      LD_LIBRARY_PATH: [extraLib, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':'),
    },
  });

  const win = await app.firstWindow();
  const errors = [];
  win.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 160)); });
  win.on('pageerror', (e) => errors.push('PAGEERROR: ' + e.message.slice(0, 160)));

  const fail = async (msg) => { console.error('FAIL: ' + msg); try { await app.close(); } catch {} process.exit(1); };

  // ---- 1. Splash: shell luôn đặt flag + phần tử tự gỡ sau <=3s ----
  const splashFlag = await win.waitForFunction(
    () => !!window.__dtSplashShown, null, { timeout: 10000 }
  ).then(() => true).catch(() => false);
  if (!splashFlag) fail('window.__dtSplashShown không tồn tại — shell chưa được tiêm');
  const splashGone = await win.waitForFunction(
    () => !document.getElementById('dt-splash'), null, { timeout: 8000 }
  ).then(() => true).catch(() => false);
  if (!splashGone) fail('Splash #dt-splash không biến mất');
  console.log('1. Splash OK (shown + removed)');

  // ---- 2. Shell chrome phải được tiêm vào DOM ----
  try {
    await win.waitForSelector('#dt-chrome', { timeout: 10000 });
  } catch { fail('Không thấy #dt-chrome (titlebar shell)'); }
  for (const [sel, label] of [
    ['.dt-aerial', 'nền Aerial .dt-aerial'],
    ['.dt-veil', 'lớp sương .dt-veil'],
    ['.dt-window-controls', 'cụm nút .dt-window-controls'],
    ['.dt-tape', 'file tape .dt-tape'],
  ]) {
    const n = await win.$eval('body', (b, s) => b.querySelectorAll(s).length, sel).catch(() => 0);
    if (!n) fail('Thiếu ' + label);
  }
  const noDrag = await win.$eval('.dt-window-controls', el =>
    getComputedStyle(el).webkitAppRegion || getComputedStyle(el).getPropertyValue('-webkit-app-region')).catch(() => '');
  if (!/no-drag/.test(noDrag)) fail('Nút window-control thiếu -webkit-app-region:no-drag');
  const dragOk = await win.$eval('.dt-chrome-drag', el => {
    const v = getComputedStyle(el).webkitAppRegion || getComputedStyle(el).getPropertyValue('-webkit-app-region');
    return /drag/.test(v) && !/no-drag/.test(v);
  }).catch(() => false);
  if (!dragOk) fail('Vùng kéo .dt-chrome-drag thiếu -webkit-app-region:drag');
  console.log('2. Shell chrome OK (aerial + veil + tape + nút no-drag + vùng drag)');

  // ---- 3. App web vẫn hoạt động độc lập (sidebar render, tool vào được) ----
  try { await win.waitForSelector('.tool-item', { timeout: 30000 }); }
  catch { fail('Sidebar .tool-item không render — app gốc chết vì shell'); }
  await win.evaluate(() => {
    const items = [...document.querySelectorAll('.tool-item')];
    const t = items.find((el) => /chỉnh sửa|edit/i.test(el.textContent));
    if (t) t.click();
  });
  try { await win.waitForSelector('#upload-zone, .home-upload-zone, #thumbnail-grid', { timeout: 20000 }); }
  catch { fail('Tool edit không mở được'); }
  console.log('3. App web OK (sidebar + tool edit vẫn chạy)');

  // ---- 4. API bridge phải có (preload expose) ----
  const hasBridge = await win.evaluate(() => ({
    desktop: !!window.__pdfDesktop,
    save: typeof window.__desktopSave === 'function',
    ctrl: typeof window.__pdfDesktop?.winControl === 'function',
    menu: typeof window.__pdfDesktop?.openMenu === 'function',
  }));
  if (!hasBridge.desktop || !hasBridge.save || !hasBridge.ctrl || !hasBridge.menu)
    fail('Thiếu bridge __pdfDesktop: ' + JSON.stringify(hasBridge));
  console.log('4. Bridge OK');

  // ---- 5. File tape cập nhật khi bơm PDF vào ----
  const fixture = path.join(appDir, '..', 'test-6pages.pdf');
  const input = await win.$('input[type="file"]');
  if (!input) fail('Không thấy input[type=file]');
  await input.setInputFiles(fixture);
  await win.waitForFunction(() => {
    const g = document.getElementById('thumbnail-grid');
    return g && g.querySelectorAll('.thumbnail-card, .unified-card').length >= 6;
  }, null, { timeout: 45000 });
  const tapeOk = await win.waitForFunction(() => {
    const tape = document.querySelector('.dt-tape');
    if (!tape) return false;
    const txt = tape.textContent || '';
    return /test-6pages/i.test(txt) && /\b6\b/.test(txt);
  }, null, { timeout: 15000 }).then(() => true).catch(() => false);
  if (!tapeOk) {
    const t = await win.$eval('.dt-tape', el => el.textContent).catch(() => '(none)');
    fail('File tape không hiện tên/số trang sau khi load PDF: ' + t.slice(0, 120));
  }
  console.log('5. File tape OK (hiện tên file + 6 trang)');

  // ---- 6. IPC minimize không gây crash + menu native mở được ----
  const minimized = await win.evaluate(async () => {
    try { await window.__pdfDesktop.winControl('min'); return true; } catch { return false; }
  });
  if (!minimized) fail('winControl IPC lỗi');
  await new Promise(r => setTimeout(r, 400));
  const restored = await app.evaluate(({ BrowserWindow }) => {
    const w = BrowserWindow.getAllWindows()[0];
    if (w.isMinimized()) w.restore();
    w.show();
    return !w.isMinimized();
  }).catch(() => false);
  if (!restored) fail('Restore sau minimize lỗi');
  const menuOk = await win.evaluate(async () => {
    try { await window.__pdfDesktop.openMenu(); return true; } catch { return false; }
  });
  if (!menuOk) fail('openMenu IPC lỗi');
  await new Promise(r => setTimeout(r, 600));
  console.log('6. Window controls + menu IPC OK');

  // ---- 7. Kéo-thả file vào CỬA SỔ (không phải zone) phải route vào edit tool ----
  await win.keyboard.press('Escape'); // về home + reset
  await win.waitForFunction(() => window.location.hash === '#home', null, { timeout: 8000 }).catch(() => {});
  const dragOk2 = await win.evaluate(async () => {
    try {
      const res = await fetch('app://web/test-6pages.pdf');
      const blob = await res.blob();
      const fake = new File([blob], 'test-6pages.pdf', { type: 'application/pdf' });
      const dt = new DataTransfer();
      dt.items.add(fake);
      window.dispatchEvent(new DragEvent('dragover', { dataTransfer: dt, bubbles: true, cancelable: true }));
      const painted = !!document.getElementById('dt-drop-hint');
      window.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));
      for (let i = 0; i < 30; i++) {
        await new Promise(r => setTimeout(r, 500));
        const grid = document.getElementById('thumbnail-grid');
        if (window.location.hash === '#edit' && grid && grid.querySelectorAll('.unified-card, .thumbnail-card').length >= 6)
          return { painted, routed: true };
      }
      return { painted, routed: false };
    } catch (e) { return { painted: false, routed: false, err: String(e).slice(0, 100) }; }
  });
  if (!dragOk2.painted) fail('Lớp phủ kéo-thả #dt-drop-hint không hiện khi dragover toàn cửa sổ');
  if (!dragOk2.routed) fail('Drop file toàn cửa sổ không route vào edit tool: ' + JSON.stringify(dragOk2));
  console.log('7. Window drag-drop OK');

  // ---- 8. Console errors của renderer phải sạch (chỉ cho phép lỗi mạng khi offline) ----
  const real = errors.filter(e => !/ERR_|Failed to load resource|net::/.test(e));
  if (real.length) fail('Console có lỗi: ' + JSON.stringify(real.slice(0, 4)));
  console.log('8. Console sạch');

  await app.close();
  console.log('\nSHELL-TEST: ALL PASS ' + (offline ? '(OFFLINE)' : '(online)'));
  process.exit(0);
})().catch(e => { console.error('CRASH: ' + e.message); process.exit(1); });
