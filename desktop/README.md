# PDF Tools — Desktop App (Windows / macOS / Linux)

Bản desktop chạy **offline hoàn toàn** của 25 công cụ xử lý PDF, giao diện y hệt web.

## Chạy thử từ mã nguồn (dev)

```bash
cd desktop
npm install
npm start          # mở app Electron
npm run smoke      # test khói: UI + mở PDF + libs (cần display Linux hoặc xvfb)
OFFLINE=1 npm run smoke   # ép mất mạng qua proxy chặn — vẫn PASS = offline chuẩn
```

## Build bản cài đặt Windows (trên máy Windows)

```bash
cd desktop
npm install
npm run build:win
```
Output trong `desktop/dist/`:
- `PDF Tools Setup <version>.exe` — installer NSIS (khuyên dùng, có shortcut + icon)
- `PDF-Tools-<version>-Portable.exe` — 1 file exe chạy thẳng, không cần cài

## Build tự động bằng GitHub Actions

Push `desktop/**` lên main hoặc chạy workflow **Build Desktop App (Windows)**
(tab Actions) → tải artifact `pdf-tools-desktop-windows`.

## Kiến trúc offline

| Thành phần | Web | Desktop |
|---|---|---|
| pdf-lib, pdfjs, Sortable | CDN unpkg | `desktop/vendor/` (intercept về local) |
| Google Fonts (có vietnamese) | fonts.googleapis.com | `desktop/fonts/` (self-host) |
| Service worker / PWA | có | **chặn** — không cần cache network |
| Lưu file kết quả | trình duyệt tải | hộp thoại **Save As** gốc Windows |
| Backend Python (convert) | tùy chọn | không bắt buộc — 100% client-side |

Main process (`main.cjs`) phục vụ nguyên bộ web app qua custom scheme `app://web/`
(secure origin → fetch/Worker/showSaveFilePicker hoạt động) và chuyển hướng mọi
yêu cầu CDN sang file local, kể cả trong production build (extraResources).

## Vỏ desktop "Aerial Deck" (v6.1)

`desktop/shell/` chứa titlebar tùy biến KHÔNG nằm trong repo web: main process
tiêm `shell.css + shell.js` vào index.html ngay khi phục vụ (host `app://desktop-shell/`).

| Thành phần | Nguồn |
|---|---|
| Titlebar kính 46px + file tape (tên/số trang/nhóm/dung lượng) | `shell/shell.js` — chỉ ĐỌC DOM app, poll 600ms |
| Nền núi Aerial-Ember cuộn 90s | `shell/bg_ember.jpg` (ảnh html5up Aerial, color-grade sang Ember Ink) |
| Splash + logo pulse | `shell/shell.js`, tự gỡ ≤3.5s |
| Kéo-thả file toàn cửa sổ | bắt `dragover/drop` ở window, route qua `__pendingPdfFile` |
| Menu native Tệp/Xem/Trợ giúp | `buildMenu()` trong main.cjs — Alt để hiện |
| Nút min/max/close | IPC `dt-win` (preload `__pdfDesktop.winControl`) |

Test vỏ: `node shell-test.cjs` (8 bước, chạy được cả `OFFLINE=1`).
Theme sáng tự ẩn núi theo chủ đích (ember-trên-trắng = lệch hệ màu).

## Trang chủ chung (web + desktop) v6.1

Trang chủ hiển thị: lưới **đủ 25 công cụ** (click vào thẳng tool + đúng chế độ),
ô tìm kiếm (không dấu cũng khớp), "Gần đây trên máy này" (tên · dung lượng ·
số trang · tool · thời gian) và bộ đếm sử dụng. Toàn bộ chỉ lưu `localStorage`
trên máy — không network, không gửi đi đâu (`js/utils/recent.js`).
Test: `node /opt/data/scripts/test-home.cjs` (Playwright, 7 bước).
