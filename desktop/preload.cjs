// preload.cjs — cầu nối desktop cho web app.
// Web app tải kết quả qua <a download href="blob:...|data:...">. Electron 31
// KHÔNG tải được blob: trên custom scheme -> ta chặn anchor.click() trong MAIN
// WORLD, đọc bytes trong renderer rồi gửi qua IPC để main process mở hộp thoại
// Save As gốc của Windows và ghi file.
const { contextBridge, ipcRenderer, webFrame } = require('electron');

const hookSrc = `
  (function () {
    if (window.__pdfDesktopHook) return;
    window.__pdfDesktopHook = true;
    const origClick = HTMLAnchorElement.prototype.click;
    async function desktopSave(a) {
      try {
        const name = a.download || 'document.pdf';
        let buf = null;
        if (a.href.startsWith('blob:')) {
          const res = await fetch(a.href);
          buf = await res.arrayBuffer();
        } else if (a.href.startsWith('data:')) {
          const b64 = (a.href.split(',')[1]) || '';
          const raw = atob(b64);
          const u8 = new Uint8Array(raw.length);
          for (let i = 0; i < raw.length; i++) u8[i] = raw.charCodeAt(i);
          buf = u8.buffer;
        }
        if (!buf) return false;
        await window.__desktopSave(name, buf);
        return true;
      } catch (e) {
        console.error('desktop-save failed:', e);
        return false;
      }
    }
    HTMLAnchorElement.prototype.click = function () {
      const href = this.href || '';
      if (this.hasAttribute('download') &&
          (href.startsWith('blob:') || href.startsWith('data:'))) {
        desktopSave(this);
        return;
      }
      return origClick.apply(this, arguments);
    };
  })();
`;

// Hàm cho main world gọi xuống main process
contextBridge.exposeInMainWorld('__desktopSave', async (name, arrayBuf) => {
  return ipcRenderer.invoke('desktop-save', name, arrayBuf);
});

// v6.1: cầu nối cho vỏ desktop (titlebar tự vẽ) — API riêng, không đụng __desktopSave
contextBridge.exposeInMainWorld('__pdfDesktop', {
  winControl: async (action) => ipcRenderer.invoke('dt-win', action),
  isMaximized: async () => ipcRenderer.invoke('dt-maximized'),
  openMenu: async () => ipcRenderer.invoke('dt-menu', true),
});

// Bơm hook vào main world của MỌI trang (chạy trước page JS)
webFrame.executeJavaScript(hookSrc).catch(() => {});
