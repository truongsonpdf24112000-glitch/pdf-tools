// js/utils/config.js — Backend URL configuration
// Auto-detect: chỉ localhost (cloud đã bỏ v6.2.4 — file người dùng không rời máy)
//
// DESKTOP: main.cjs spawn engine PyMuPDF cục bộ (127.0.0.1 + token) và tiêm
// window.__pdfEngine = {url, token}. Tool "Sửa chữ" ƯU TIÊN engine này.
// Nếu là desktop mà engine chết -> KHÔNG fallback cloud: lời hứa của bản
// desktop là file không rời máy. getBackendUrl() giữ nguyên cho tool khác.

// v6.2.4: ĐÃ BỎ cloud URL — file của người dùng không rời máy. Ai cần tool
// nặng trên web thì tự chạy backend ở máy mình (backend/server.py, port 5001).
const BACKEND_URLS = [
  'http://localhost:5001',                          // Backend tự chạy trên máy user
];

let cachedBackendUrl = null;

export function getDesktopEngine() {
  const eng = (typeof window !== 'undefined') ? window.__pdfEngine : null;
  return (eng && eng.url) ? eng : null;
}

// Endpoint cho tool Sửa chữ: engine desktop -> không có thì backend web/cloud
// -> cũng không thì null (UI phải tự hiện hướng dẫn).
export async function getEditTextEndpoint() {
  const eng = getDesktopEngine();
  if (eng) {
    try {
      const r = await fetch(`${eng.url}/health`, { signal: AbortSignal.timeout(3000) });
      if (r.ok) return { url: eng.url, token: eng.token || '', desktop: true };
    } catch { /* engine không đáp -> về backend thường */ }
    // Desktop mà engine chết: báo null, KHÔNG đẩy file lên cloud.
    return null;
  }
  const backend = await getBackendUrl();
  return backend ? { url: backend, token: '', desktop: false } : null;
}

export async function getBackendUrl() {
  if (cachedBackendUrl) return cachedBackendUrl;

  // Try each URL, return first one that responds
  for (const url of BACKEND_URLS) {
    try {
      const resp = await fetch(`${url}/health`, {
        mode: 'cors',
        signal: AbortSignal.timeout(2000)
      });
      if (resp.ok) {
        cachedBackendUrl = url;
        console.log(`Backend found at: ${url}`);
        return cachedBackendUrl;
      }
    } catch {}
  }

  // All failed
  console.warn('No backend available');
  return null;
}

export default BACKEND_URLS[0]; // Local backend — cloud đã bỏ từ v6.2.4
