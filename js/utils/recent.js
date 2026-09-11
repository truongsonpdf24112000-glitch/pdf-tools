// js/utils/recent.js — Hồ sơ làm việc cục bộ (chỉ localStorage, KHÔNG rời máy).
// 2 khóa: pdf-tools-recent (mảng file gần mở) + pdf-tools-stats (đếm thao tác).
// Mọi hàm bọc try/catch: hỏng bộ nhớ cũng không được làm chết tool.
const R_KEY = 'pdf-tools-recent';
const S_KEY = 'pdf-tools-stats';
const MAX_R = 12;

function read(k, fb) {
  try { return JSON.parse(localStorage.getItem(k)) || fb; } catch { return fb; }
}
function write(k, v) {
  try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* quota/cycle */ }
}

/** Ghi nhận 1 file vừa được MỞ vào tool. toolId: 'edit'|'convert'|'advanced'|'special' */
export function noteOpen({ tool, toolLabel, name, size = 0, pages = 0 }) {
  try {
    if (!name) return;
    const list = read(R_KEY, []);
    const now = Date.now();
    const i = list.findIndex(f => f.name === name && f.tool === tool);
    if (i >= 0) list.splice(i, 1);
    list.unshift({ name, size, pages, tool, toolLabel, t: now });
    write(R_KEY, list.slice(0, MAX_R));
    const s = read(S_KEY, { opens: 0, downloads: 0, bytes: 0 });
    s.opens++;
    write(S_KEY, s);
  } catch { /* noop */ }
}

/** Ghi nhận 1 kết quả vừa tải về (gắn ở PDFEngine.download — 1 chỗ duy nhất). */
export function noteDownload(bytes = 0) {
  try {
    const s = read(S_KEY, { opens: 0, downloads: 0, bytes: 0 });
    s.downloads++;
    s.bytes += bytes || 0;
    write(S_KEY, s);
  } catch { /* noop */ }
}

export function getRecent() { return read(R_KEY, []); }
export function getStats() { return read(S_KEY, { opens: 0, downloads: 0, bytes: 0 }); }

export function timeAgo(ts) {
  const d = Math.floor((Date.now() - ts) / 1000);
  if (d < 60) return 'vừa xong';
  if (d < 3600) return Math.floor(d / 60) + ' phút trước';
  if (d < 86400) return Math.floor(d / 3600) + ' giờ trước';
  const days = Math.floor(d / 86400);
  if (days === 1) return 'hôm qua';
  if (days < 7) return days + ' ngày trước';
  return new Date(ts).toLocaleDateString('vi-VN');
}
