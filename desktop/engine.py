#!/usr/bin/env python3
"""Engine cục bộ cho PDF Tools Desktop — sửa chữ PDF đồng nhất font, chạy offline.

Electron spawn file này như tiến trình con (cổng随机, chỉ bind 127.0.0.1).
Chỉ dùng stdlib + pymupdf, để đóng gói bằng PyInstaller thành engine.exe.

Chạy thử trực tiếp:  python desktop/engine.py --port 5099
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# tìm edit_text.py: khi đóng gói (PyInstaller) nó nằm cạnh file này;
# khi dev: nằm ở backend/ của repo
_MEIPASS = getattr(sys, "_MEIPASS", None)          # PyInstaller: thư mục giải nén tạm
_HERE = _MEIPASS if _MEIPASS else os.path.dirname(os.path.abspath(__file__))
for _cand in (_HERE,
              os.path.join(_HERE, "..", "backend"),          # dev: repo gốc/backend
              os.path.join(os.path.dirname(_HERE), "backend")):  # if _HERE is repo root
    if os.path.isfile(os.path.join(_cand, "edit_text.py")):
        sys.path.insert(0, _cand)
        break

import pymupdf as fitz  # noqa: E402
from edit_text import edit_pdf_bytes  # noqa: E402

MAX_BYTES = 50 * 1024 * 1024
TOKEN = os.environ.get("PDFTOOLS_ENGINE_TOKEN", "")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # ---------------- helpers ----------------
    def log_message(self, format, *args):  # noqa: A002 — giữ đúng chữ ký cha
        pass                                   # im lặng, không rác log desktop

    def _cors(self):
        return {"Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, X-PDFTools-Token",
                "Access-Control-Max-Age": "600"}

    def _send(self, code, body: bytes, ctype="application/json", download=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if code != 204:                        # 204 không được kèm Content-Length
            self.send_header("Content-Length", str(len(body)))
        for k, v in self._cors().items():
            self.send_header(k, v)
        if download:
            self.send_header("Content-Disposition",
                             f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _authorized(self):
        if not TOKEN:
            return True
        return (self.headers.get("X-PDFTools-Token") or "") == TOKEN

    # ---------------- routes ----------------
    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        if self.path.startswith("/health"):
            self._json(200, {"status": "ok", "engine": "pymupdf-desktop",
                             "pymupdf": fitz.__version__ if hasattr(fitz, "__version__") else "?"})
        else:
            self._json(404, {"error": "Endpoint không tồn tại"})

    def do_POST(self):
        # ĐỌC HẾT BODY TRƯỚC KHI TRẢ LỜI — với HTTP/1.1 keep-alive, trả lời sớm
        # mà chưa tiêu thụ body làm lệch luồng request kế tiếp (triệu chứng:
        # request đầu OK, mọi request sau treo vô hạn).
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_BYTES:
            self.close_connection = True            # body chưa đọc: bỏ kết nối
            return self._json(413, {"error": "File quá lớn (tối đa 50MB)"})
        body = self.rfile.read(length) if length > 0 else b""

        if not self._authorized():
            return self._json(403, {"error": "Không có quyền truy cập engine"})
        preview = self.path.endswith("/preview")
        if not self.path.startswith("/edit-text"):
            return self._json(404, {"error": "Endpoint không tồn tại"})
        if length <= 0:
            return self._json(400, {"error": "Thiếu dữ liệu file"})

        raw_ctype = self.headers.get("Content-Type") or ""
        ctype = raw_ctype.split(";", 1)[0].strip().lower()   # CHỈ lower media-type;
        # boundary phân biệt hoa/thường — lower cả chuỗi là split hỏng (multipart
        # từ trình duyệt luôn có boundary kiểu ----WebKitFormBoundaryXyZ...).
        if "multipart/form-data" in ctype:
            fields = _parse_multipart(body, raw_ctype)
            data = fields.get("file", b"")
            rules_raw = fields.get("rules", "[]")
            pages = (fields.get("pages") or "").strip() or None
            shrink = (fields.get("shrink") or "1") != "0"
            filename = fields.get("__filename__", "document.pdf")
        else:
            try:
                payload = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"error": "Dữ liệu gửi lên không hợp lệ"})
            import base64
            try:
                data = base64.b64decode(payload.get("pdf", "") or "", validate=True)
            except ValueError:
                return self._json(400, {"error": "File PDF không hợp lệ"})
            rules_raw = json.dumps(payload.get("rules", []))
            pages = (payload.get("pages") or "").strip() or None
            shrink = payload.get("shrink", True)
            filename = payload.get("filename", "document.pdf")

        if not data.startswith(b"%PDF"):
            return self._json(400, {"error": "File này không phải PDF thật. "
                                             "Nếu nguồn là Word, hãy sửa trong Word rồi xuất PDF."})
        try:
            rules = json.loads(rules_raw)
        except ValueError:
            return self._json(400, {"error": "Danh sách từ tìm/thay không hợp lệ"})

        try:
            res = edit_pdf_bytes(data, rules, pages=pages, shrink=bool(shrink),
                                 dry_run=preview)
        except ValueError as ve:
            return self._json(400, {"error": str(ve)})
        except Exception:
            return self._json(500, {"error": "Không sửa được file PDF này"})

        if "error" in res.report:
            return self._json(422, res.report)   # veto: {error, rules, warnings} đủ cho UI
        if preview:
            return self._json(200, res.report)
        if not res.report.get("changes") or res.pdf is None:
            return self._json(400, {**res.report,
                                    "error": "Không tìm thấy chữ cần sửa trong file "
                                             "(kiểm tra hoa/thường và dấu cách)."})
        name = os.path.splitext(os.path.basename(filename))[0] or "document"
        return self._send(200, res.pdf, "application/pdf", f"{name}_da_sua.pdf")


def _parse_multipart(body: bytes, ctype: str) -> dict:
    """Trích field từ multipart/form-data — chỉ đủ dùng cho engine cục bộ."""
    import re
    m = re.search(r'boundary=("?)([^";]+)\1', ctype)
    if not m:
        return {}
    boundary = ("--" + m.group(2)).encode()
    out: dict = {}
    for part in body.split(boundary):
        if b"Content-Disposition" not in part:
            continue
        head, _, content = part.partition(b"\r\n\r\n")
        head_s = head.decode("latin-1")
        nm = re.search(r'name="([^"]*)"', head_s)
        if not nm:
            continue
        fn = re.search(r'filename="([^"]*)"', head_s)
        val = content[:-2] if content.endswith(b"\r\n") else content
        if fn:
            out["__filename__"] = fn.group(1)
            if nm.group(1) == "file":
                out["file"] = val
        else:
            out[nm.group(1)] = val.decode("utf-8", "replace")
    return out


def _hide_console_windows():
    """Bản build Windows: chạy với console (cần cho stdout handshake) nhưng ẩn
    cửa sổ đen đi — ShowWindow(SW_HIDE) trên console window của chính tiến trình."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)   # SW_HIDE
    except Exception:
        pass


def main():
    _hide_console_windows()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    # báo cổng thật (0 = OS chọn) cho Electron đọc qua stdout
    print(f"ENGINE_READY {srv.server_address[1]}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
