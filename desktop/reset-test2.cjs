// reset-test2 — kiểm tra nút ✕ Xóa file ở tool Nâng cao + Chuyển đổi
const { chromium } = require('playwright-core');
const { spawn } = require('child_process');
const path = require('path'); const fs = require('fs');
const appDir = __dirname;
const extraLib = '/opt/data/elextra/root/usr/lib/x86_64-linux-gnu';
const env = { ...process.env, LD_LIBRARY_PATH: [extraLib, process.env.LD_LIBRARY_PATH||''].filter(Boolean).join(':'), DISPLAY: process.env.DISPLAY || ':99' };
(async () => {
  const port = 9500 + Math.floor(Math.random()*80);
  const udd = fs.mkdtempSync('/tmp/d2udd-');
  const proc = spawn(path.join(appDir,'node_modules','.bin','electron'),
    [appDir,'--no-sandbox','--disable-gpu','--disable-dev-shm-usage',`--remote-debugging-port=${port}`,`--user-data-dir=${udd}`], { env });
  let ok=false; for (let i=0;i<40;i++){ await new Promise(r=>setTimeout(r,500)); try{ const t=await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); if(t.webSocketDebuggerUrl){ok=true;break;} }catch{} }
  if(!ok) throw new Error('no CDP');
  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
  const win = browser.contexts()[0].pages().find(p=>p.url().startsWith('app://web'));
  const errs=[]; win.on('pageerror', e => errs.push(e.message.slice(0,200)));
  await win.waitForSelector('.tool-item', { timeout: 30000 });

  // ===== ADVANCED =====
  await win.evaluate(()=>document.querySelector('.tool-item[data-tool="advanced"]').click());
  await win.waitForTimeout(1000);
  let inp = await win.$('#file-input');
  await inp.setInputFiles(path.join(appDir,'..','test-6pages.pdf'));
  await win.waitForFunction(()=>{const z=document.getElementById('upload-zone');return z&&z.classList.contains('compact')&&document.getElementById('reset-file-btn');},null,{timeout:30000});
  console.log('ADV: file loaded, nút xóa hiển thị');
  await win.evaluate(()=>document.getElementById('reset-file-btn').click());
  await win.waitForFunction(()=>{const z=document.getElementById('upload-zone');return z&&!z.classList.contains('compact')&&document.getElementById('results-area').style.display==='none';},null,{timeout:8000});
  const advZone = await win.evaluate(()=>document.getElementById('upload-zone').className + '|' + !!document.getElementById('reset-file-btn'));
  if (advZone.includes('compact') || advZone.includes('true')) throw new Error('ADV reset failed: '+advZone);
  // mở lại file sau reset
  inp = await win.$('#file-input');
  await inp.setInputFiles(path.join(appDir,'..','test-3pages-b.pdf'));
  await win.waitForFunction(()=>{const h=document.querySelector('#upload-zone .upload-text h3');return h&&/3pages/.test(h.textContent);},null,{timeout:30000});
  console.log('ADV: mở file mới sau reset OK');

  // ===== CONVERT (pdf-to-jpg) =====
  await win.evaluate(()=>document.querySelector('.tool-item[data-tool="convert"]').click());
  await win.waitForTimeout(1000);
  await win.evaluate(()=>{const b=[...document.querySelectorAll('.mode-btn')].find(x=>/PDF→Ảnh/.test(x.textContent));b&&b.click();});
  await win.waitForTimeout(500);
  inp = await win.$('#file-input');
  await inp.setInputFiles(path.join(appDir,'..','test-6pages.pdf'));
  await win.waitForFunction(()=>document.getElementById('reset-file-btn'),null,{timeout:30000});
  console.log('CVT: file loaded, nút xóa hiển thị');
  await win.evaluate(()=>document.getElementById('reset-file-btn').click());
  await win.waitForFunction(()=>{const z=document.getElementById('upload-zone');return z&&!z.classList.contains('compact');},null,{timeout:8000});
  const cvtState = await win.evaluate(()=>({zone:document.getElementById('upload-zone').className, hasReset:!!document.getElementById('reset-file-btn')}));
  if (cvtState.hasReset) throw new Error('CVT reset failed: '+JSON.stringify(cvtState));
  console.log('CVT: zone về kéo thả OK');

  if (errs.length) throw new Error('pageerrors: '+errs.join(' | '));
  await browser.close().catch(()=>{}); proc.kill();
  console.log('RESET-TEST2 PASS');
})().catch(e=>{ console.error('RESET-TEST2 FAIL:', e.message); try{proc.kill()}catch{}; process.exit(1); });
