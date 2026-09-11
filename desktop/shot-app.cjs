// shot-app.cjs — chụp màn hình Electron app (online/offline) để mắt thấy vỏ desktop
const { _electron: electron } = require('playwright-core');
const path = require('path');
(async () => {
  const extraLib = '/opt/data/elextra/root/usr/lib/x86_64-linux-gnu';
  const app = await electron.launch({
    executablePath: path.join(__dirname, 'node_modules', '.bin', 'electron'),
    args: [__dirname, '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
    env: { ...process.env, DISPLAY: ':99',
      LD_LIBRARY_PATH: [extraLib, process.env.LD_LIBRARY_PATH].filter(Boolean).join(':') },
  });
  const win = await app.firstWindow();
  await win.waitForSelector('#dt-chrome', { timeout: 15000 });
  await win.waitForSelector('.tool-item', { timeout: 30000 });
  // mở tool edit cho giống khi dùng thật
  await win.evaluate(() => {
    const items = [...document.querySelectorAll('.tool-item')];
    const t = items.find(el => /chỉnh sửa|edit/i.test(el.textContent));
    if (t) t.click();
  });
  await win.waitForTimeout(2500);
  const out = process.env.OUT || '/opt/data/pdf-tools-mockups/shots/desktop_real.png';
  await win.screenshot({ path: out });
  console.log('saved', out);
  // thử theme light
  await win.evaluate(() => document.getElementById('theme-toggle')?.click());
  await win.waitForTimeout(1200);
  await win.screenshot({ path: out.replace('.png', '_light.png') });
  console.log('saved', out.replace('.png', '_light.png'));
  await app.close();
})().catch(e => { console.error('CRASH', e.message); process.exit(1); });
