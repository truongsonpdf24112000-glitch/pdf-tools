"""Sửa chữ trong PDF đồng nhất font — engine của tool "Sửa chữ PDF".

Chiến lược 3 bước (không bước nào được bỏ, thiếu 1 là chữ mới sẽ LỘ):
  1. Đọc THÔNG SỐ GỐC của chữ cần sửa từ chính file PDF (font, size, màu, baseline).
  2. Redaction xóa ĐÚNG TỪNG GLYPH cũ, không đụng ảnh/đường kẻ/khung bảng.
  3. Viết chữ mới bằng font cùng họ rồi nhúng subset -> trông như font gốc.

PyMuPDF >= 1.24 (redaction cắt theo glyph). Không dùng doc.extract_font(): font
subset trích ra đã bị cắt cmap + metric nên số đo sai, phải tìm file .ttf đầy đủ.
"""

from __future__ import annotations

import re
import subprocess
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz

try:                                  # chạy như package backend/
    from . import cid_reuse
except ImportError:                   # server.py/desktop chạy file rời
    import cid_reuse

# Tên font trong PDF hay có prefix subset 6 ký tự: "ABCDEF+TimesNewRomanPSMT"

# Font chuẩn PDF (Base-14) không nhúng -> PyMuPDF dựng sẵn, giống hệt bản gốc.
_BASE14 = {
    "times-roman": "tiro", "times-bold": "tibo", "times-italic": "tiit",
    "times-bolditalic": "tabi", "helvetica": "helv", "helvetica-bold": "hebo",
    "helvetica-oblique": "heit", "helvetica-boldoblique": "hebi",
    "courier": "cour", "courier-bold": "cobo", "courier-oblique": "coit",
    "courier-boldoblique": "cobi", "symbol": "symb", "zapf-dingbats": "zapf",
}

# Tên hay gặp -> tên họ font mà fontconfig hiểu
_ALIASES = {
    "timesnewromanpsmt": "times new roman", "timesnewromanps": "times new roman",
    "times": "times new roman", "timesroman": "times new roman",
    "arialmt": "arial", "helvetica": "arial", "courier": "courier new",
    "calibri": "carlito", "cambria": "caladea", "segoeui": "noto sans",
    "dejavusansbook": "dejavu sans", "bevietnampro": "be vietnam pro",
}

# Máy Linux/Render thường không có font Microsoft -> dùng bản metric-compatible
# (số đo từng ký tự giống hệt nên dòng chữ không bị dài/ngắn ra).
_METRIC_TWINS = {
    "times new roman": "liberation serif", "arial": "liberation sans",
    "courier new": "liberation mono", "georgia": "gelasio", "verdana": "dejavu sans",
}

MAX_RULES = 200          # chặn payload quá khổ từ web
DRIFT_TOLERANCE = 0.02   # 2% số đo -> coi như lệch font, phải cảnh báo

# ---------------------------------------------------------------- CID-reuse
# In chữ mới bằng CHÍNH font subset nhúng trong tài liệu (đọc bảng ToUnicode,
# đảo unicode->mã glyph) và DỰNG LẠI nguyên văn cấu trúc toán tử vẽ chữ gốc
# (Tf/Tr/matrix của block trong content stream) — chỉ đổi mã glyph. Nhờ vậy:
#  - không cần file font trên máy (font thương mại Gilroy/Century... vẫn in lại
#    được nét thật, cả tiếng Việt có dấu nếu tài liệu từng in ký tự đó);
#  - idempotent thật sự 0 pixel (kể cả file AI/PS đặt glyph bằng ma trận kéo
#    giãn bất đẳng hướng — rawdict chỉ trả size quy về đều nên dựng lại bị
#    lệch độ đậm ~33%);
#  - chữ mới phải ĐẶT TRƯỚC khi redact (đẩy ra ngoài trang bằng sentinel cm,
#    redact xong mới dời về) — nếu không redact thấy font không còn glyph nào
#    dùng và xóa tài nguyên, hoặc ghi sau redact thì toán tử bị clean mất.
_SENTINEL = "1 0 0 1 0 -99999 cm"
_SENT_BACK = "1 0 0 1 0 0 cm"
_BLOCK_RE = re.compile(r"BT[\s\S]*?ET")
_GOP = re.compile(
    r"/(?P<res>\w+) (?P<tf>[\d.]+) Tf (?:(?P<tr>\d+) Tr )?"
    r"(?P<a>[-\d.eE]+) (?P<b>[-\d.eE]+) (?P<c>[-\d.eE]+) (?P<d>[-\d.eE]+) "
    r"(?P<e>[-\d.eE]+) (?P<f>[-\d.eE]+) Tm <(?P<hex>[0-9A-Fa-f]+)> ?Tj")
_RUN = re.compile(
    r"BT\s*(?:(/(\w+)\s+([\d.]+)\s+Tf)\s*)?"
    r"(?P<tm>(?:[-\d.eE]+\s+){5}[-\d.eE]+)\s+Tm\s*"
    r"(?:(/(\w+)\s+([\d.]+)\s+Tf)\s*)?"
    r"\[?<(?P<hex>[0-9A-Fa-f]+)>\]?\s*(?:TJ|Tj)\s*ET")


def _norm(name: str) -> str:
    name = re.sub(r"^[A-Z]{6}\+", "", name or "")
    return re.sub(r"[\s_\-]+", "", name).lower()


def _int_to_rgb(value: int) -> tuple:
    """PDF lưu màu là 1 số nguyên sRGB -> tách bit thành RGB 0..1 cho insert_text."""
    return (((value >> 16) & 255) / 255.0,
            ((value >> 8) & 255) / 255.0,
            (value & 255) / 255.0)


def _cp1252_safe(text: str) -> bool:
    """Base-14 chỉ dựng được 256 ký tự Latin-1. Tiếng Việt có dấu -> phải dùng .ttf."""
    try:
        text.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


def _style_of(pdf_font_name: str) -> tuple:
    n = _norm(pdf_font_name)
    return ("bold" in n or "black" in n or "heavy" in n), ("italic" in n or "oblique" in n)


def _fc_match(spec: str) -> tuple:
    """fc-match KHÔNG bao giờ trả rỗng: thiếu font nó đưa bừa font mặc định.
    Caller phải tự so tên họ trả về, không được tin mù quáng."""
    try:
        r = subprocess.run(["fc-match", "-f", "%{file}|%{family}|%{style}", spec],
                           capture_output=True, text=True, timeout=8)
        file_, fam, sty = (r.stdout.split("|") + ["", "", ""])[:3]
        return file_.strip(), fam.split(",")[0].strip(), sty.strip()
    except Exception:
        return "", "", ""


@dataclass
class Hit:
    """Một chỗ cần sửa + toàn bộ thông số chữ gốc tại đó."""
    page: int
    rect: "fitz.Rect"
    baseline: tuple
    text: str
    size: float
    color: tuple
    font: str
    room: float = 0.0
    warning: str = ""
    fragments: list = field(default_factory=list)   # mỗi phần = 1 dòng khớp
    text_in_rect: str = ""                          # rect mode: nội dung ô bắt được
    cid_plan: list = field(default_factory=list)    # vá-in-place CID: [(cid, frag_text)]
    cid_miss: list = field(default_factory=list)    # ký tự font gốc chưa từng in
    font_info: dict = field(default_factory=dict)   # font thay đã duyệt cho RIÊNG hit này


@dataclass
class EditResult:
    pdf: bytes | None = None
    report: dict = field(default_factory=dict)


# ---------------------------------------------------------------- dò chữ

def _norm_char(c: str) -> str:
    """NFKD + casefold một ký tự: 'ễ'→'e'+mũ+nặng, 'ﬁ'→'fi', NBSP→' '.

    Bắt buộc dùng NFKD cho CẢ HAI PHÍA (file lẫn chữ đi tìm): PDF tiếng Việt
    từ Word/keyboad thường lưu dấu là ký tự tổ hợp rời, còn ô tìm kiếm của
    người dùng là NFC — so trực tiếp thì vĩnh viễn không khớp.
    """
    return unicodedata.normalize("NFKD", c).casefold()


def _canon(hay: list, src: list) -> None:
    """Sắp dấu tổ hợp theo combining class (NFD chuẩn) dù chúng nằm ở nhiều glyph."""
    i = 0
    while i < len(hay):
        j = i
        while j < len(hay) and unicodedata.combining(hay[j]):
            j += 1
        if j - i > 1:
            order = sorted(range(i, j), key=lambda k: unicodedata.combining(hay[k]))
            hay[i:j], src[i:j] = [hay[k] for k in order], [src[k] for k in order]
        i = max(j, i + 1)


class _CharMap:
    """Toàn bộ glyph của trang, chỉ số hóa theo (dòng-block, vị trí).

    lines: list[list[char]] — char = {c, x0,y0,x1,y1, ox, oy, font, size,
           color, flags}; blocks phân tách bằng ký tự \x00 trong chuỗi chuẩn
           để cụm từ KHÔNG khớp xuyên ô bảng / xuyên cột.
    """

    @staticmethod
    def _textlog(page: fitz.Page):
        """TextLOG của PyMuPDF 1.27+: cache nội bộ, mỗi lần đọc trang chỉ parse
        một lần — mọi lần gọi sau (kể cả SAU khi redact) lấy từ cache, tức thì.
        Đây là lý do file 36MB render lại cmap nhanh gần bằng 0."""
        try:
            return page.get_textlog2
        except Exception:
            return None

    @staticmethod
    def _blocks(page: fitz.Page, fast: bool):
        """flags=3 = bỏ đồ họa/link khi trích text: trên file Illustrator 36MB
        nhanh hơn ~500 lần (0.03s vs 15s) mà vẫn đủ toàn bộ glyph. Tự lùi về
        bản đầy đủ nếu file lạ trả về rỗng."""
        if fast:
            td = page.get_text("rawdict", flags=3)
            n_chars = sum(len(s.get("chars", []))
                          for b in td["blocks"] if b.get("type") == 0
                          for l in b.get("lines", []) for s in l.get("spans", []))
            if n_chars:
                return td["blocks"]
        return page.get_text("rawdict")["blocks"]

    def __init__(self, page: fitz.Page, fast: bool = False):
        self.lines: list[list[dict]] = []
        self.hay: list[str] = []          # ký tự chuẩn hóa (1 glyph -> 0..3 ký tự)
        self.hay_src: list[tuple] = []    # (li, ci) hoặc None = ngăn cách dòng
        self.hay_sq: list[str] = []       # bản bỏ mọi khoảng trắng
        self.hay_sq_src: list[tuple] = []
        self._build(page, fast)

    def _emit(self, raw: str, li: int, ci: int):
        for nch in _norm_char(raw):
            if nch.isspace():
                self.hay.append(" "); self.hay_src.append((li, ci))
            elif nch == "\x00":
                continue
            else:
                self.hay.append(nch); self.hay_src.append((li, ci))
                if not nch.isspace():
                    self.hay_sq.append(nch); self.hay_sq_src.append((li, ci))

    def _build(self, page: fitz.Page, fast: bool = False):
        blocks = self._blocks(page, fast)
        prev_block = None
        for block in blocks:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                if prev_block is not None and block["number"] != prev_block:
                    self.hay.append("\x00"); self.hay_src.append(None)
                    self.hay_sq.append("\x00"); self.hay_sq_src.append(None)
                prev_block = block["number"]
                chars = []
                for span in line.get("spans", []):
                    for ch in span.get("chars", []):
                        b = ch["bbox"]
                        chars.append({"c": ch["c"], "x0": b[0], "y0": b[1],
                                      "x1": b[2], "y1": b[3],
                                      "ox": ch["origin"][0], "oy": ch["origin"][1],
                                      "font": span["font"], "size": round(span["size"], 3),
                                      "color": _int_to_rgb(span["color"]),
                                      "flags": span.get("flags", 0),
                                      "dir": line.get("dir", (1, 0))})
                if not chars:
                    continue
                li = len(self.lines)
                self.lines.append(chars)
                # gạch nối mềm / hyphen cuối dòng: 'phát triển-\nthương mại' bắc cầu
                k = len(chars) - 1
                while k >= 0 and chars[k]["c"].isspace():
                    k -= 1
                hyphen = k >= 0 and chars[k]["c"] in ("-", "\u2010", "\u00ad")
                for ci, ch in enumerate(chars):
                    if ch["c"] == "\u00ad":
                        continue
                    if hyphen and ci == k:
                        continue
                    self._emit(ch["c"], li, ci)
                if not hyphen:
                    self.hay.append(" "); self.hay_src.append(None)
                    # (dấu cách nối dòng KHÔNG vào bản squish)
        _canon(self.hay, self.hay_src)
        _canon(self.hay_sq, self.hay_sq_src)

    def _ranges(self, needle_norm: str, hay: str, src: list):
        out, start = [], 0
        while True:
            i = hay.find(needle_norm, start)
            if i < 0:
                return out
            out.append(src[i:i + len(needle_norm)])
            start = i + 1

    def matches(self, needle: str) -> list[dict]:
        """Mọi vị trí khớp: [{'groups': [(li,[ci...]),...], 'squish': bool}]."""
        nn = _norm_char(needle)
        nn = re.sub(r"\s+", " ", nn).strip()
        if not nn:
            return []
        hits = self._ranges(nn, "".join(self.hay), self.hay_src)
        exact = [self._group(r) for r in hits if any(x is not None for x in r)]
        # fallback: bỏ mọi khoảng trắng — cứu ca kerning tách mảnh 'C ộ n g'
        nsq = nn.replace(" ", "")
        if nsq:
            seen = {(li, ci) for h in exact for li, cis in h["groups"] for ci in cis[:1]}
            for r in self._ranges(nsq, "".join(self.hay_sq), self.hay_sq_src):
                g = self._group(r)
                key = {(li, cis[0]) for li, cis in g["groups"]}
                if key and not (key & seen):
                    g["squish"] = True
                    exact.append(g)
                    seen |= key
        return exact

    def _group(self, src_range: list) -> dict:
        groups: dict[int, list] = {}
        order: list[int] = []
        for src in src_range:
            if src is None:
                continue
            li, ci = src
            if li not in groups:
                groups[li] = []; order.append(li)
            if ci not in groups[li]:
                groups[li].append(ci)
        # chỉ nhận chuỗi dòng LIỀN KỀ nhau (vắt dòng thật) — không nhảy qua
        # ô bảng/khoảng trắng lớn giữa các block xa nhau
        clean: list[int] = []
        for li in order:
            if not clean or li == clean[-1] + 1:
                clean.append(li)
            else:
                clean = [li]
        return {"groups": [(li, groups[li]) for li in order if li in clean],
                "squish": False}

    def fragments(self, m: dict) -> list[dict]:
        """[(rect, baseline, style)] — mỗi fragment một DÒNG VISUAL của cụm khớp.

        Gom theo đường chân chữ (oy), KHÔNG theo nhóm block: các file AI/PS có
        nhiều mảnh chữ cùng baseline nằm rải rác trong một 'dòng' — gom theo
        block sẽ ra số dòng sai và rect lộn xộn.
        """
        by_key: dict[tuple, dict] = {}
        for li, cis in m["groups"]:
            line = self.lines[li]
            chs = [line[ci] for ci in cis if 0 <= ci < len(line)]
            for ch in chs:
                # một fragment = cùng đường chân chữ + cùng style. KHÔNG gộp
                # chung baseline khác font (file AI/PS xếp nhiều mảnh chồng nhau).
                key = (round(ch["oy"], 1), ch["font"], ch["size"], ch["color"])
                b = by_key.get(key)
                if b is None:
                    b = {"rect": fitz.Rect(ch["x0"], ch["y0"], ch["x1"], ch["y1"]),
                         "baseline": (ch["ox"], ch["oy"]), "font": ch["font"],
                         "size": ch["size"], "color": ch["color"],
                         "flags": ch["flags"], "line": li, "text": "",
                         "chs": [ch], "tilted": False}
                    by_key[key] = b
                else:
                    b["rect"] |= fitz.Rect(ch["x0"], ch["y0"], ch["x1"], ch["y1"])
                    b["chs"].append(ch)
                dx, dy = ch["dir"]
                if abs(dx - 1) > 0.01 or abs(dy) > 0.01:
                    by_key[key]["tilted"] = True
        for f_ in by_key.values():
            f_["chs"].sort(key=lambda c: c["x0"])
            f_["text"] = "".join(c["c"] for c in f_.pop("chs"))
        # chữ phải đúng thứ tự TRÁI->PHẢI trong fragment (chars từ nhiều span
        # ghép về có thể ngược thứ tự block)
        frs = sorted(by_key.values(), key=lambda f: (f["baseline"][1], f["rect"].x0))
        return frs

    def room_after(self, frag: dict, m: dict) -> float:
        li = frag["line"]
        deleted = set(m["groups"][0][1]) if m["groups"] else set()
        nxt = None
        y0, y1 = frag["rect"].y0 - 1, frag["rect"].y1 + 1
        for ci, ch in enumerate(self.lines[li]):
            if ci in deleted:
                continue
            if ch["y0"] < y1 and ch["y1"] > y0 and ch["x0"] >= frag["rect"].x1 - 0.5:
                nxt = ch["x0"] if nxt is None else min(nxt, ch["x0"])
                break
        page_w = max((c["x1"] for ln in self.lines for c in ln), default=600) + 60
        return max(0.0, (nxt if nxt is not None else page_w) - frag["rect"].x0)


def _glyph_selected(ch: dict, rect: fitz.Rect) -> bool:
    """Glyph được coi là 'ở trong ô' khi >=50% diện tích của nó nằm trong ô."""
    g = fitz.Rect(ch["x0"], ch["y0"], ch["x1"], ch["y1"])
    inter = g & rect
    if inter.is_empty:
        return False
    area = max(1e-6, g.width * g.height)
    return (inter.width * inter.height) / area >= 0.5


def hit_from_rect(page: fitz.Page, rect: fitz.Rect,
                  cmap: "_CharMap | None" = None) -> list[Hit]:
    """Chọn chỗ cần sửa bằng HÌNH CHỮ NHẬT (người dùng kẻ ô trên trang).

    Không phụ thuộc search_for/ToUnicode — file Photoshop/Illustrator export,
    font lạ, dấu NFD, chữ tách mảnh... ô chỉ cần nằm ĐÚNG CHỖ là ăn đúng glyph.
    Mỗi dòng liền kề bị ô phủ thành một fragment; redact cả cụm, ghi chữ mới
    ở dòng đầu.
    """
    cmap = cmap or _CharMap(page)
    picked: dict[int, list[int]] = {}
    for li, line in enumerate(cmap.lines):
        # KHÔNG chọn glyph khoảng trắng: khoảng trắng cuối span hàng xóm hay
        # lết vào ô (vd ô chụp 'abc' bị vớ thêm space của span Gilroy bên trái
        # -> hit sai font -> veto oan). Glyph hiện hình mới được tính.
        cis = [ci for ci, ch in enumerate(line)
               if ch["c"].strip() and _glyph_selected(ch, rect)]
        if cis:
            sel = set(cis)
            picked[li] = [ci for ci in range(cis[0], cis[-1] + 1)
                          if ci in sel or not line[ci]["c"].strip()]
    if not picked:
        return []
    order = sorted(picked)
    runs, cur = [], [order[0]]
    for li in order[1:]:
        if li == cur[-1] + 1:
            cur.append(li)
        else:
            runs.append(cur); cur = [li]
    runs.append(cur)

    hits = []
    for run in runs:
        frs = cmap.fragments({"groups": [(li, picked[li]) for li in run]})
        frs = [f for f in frs if f["text"].strip()]        # bỏ mảnh toàn khoảng trắng
        if not frs:
            continue
        text_parts = [f["text"].strip() for f in frs]
        f0 = frs[0]
        m_groups = [(fr["line"], picked[fr["line"]]) for fr in frs]
        m = {"groups": m_groups, "squish": False}
        room = cmap.room_after(f0, m)
        n_lines = len({round(fr["baseline"][1], 1) for fr in frs})
        h = Hit(page.number, f0["rect"], f0["baseline"], " ".join(text_parts),
                f0["size"], f0["color"], f0["font"], room=room, fragments=frs,
                text_in_rect=" ".join(text_parts).strip())
        if n_lines > 1:
            h.warning = f"ô phủ {n_lines} dòng — chữ mới đặt ở dòng đầu"
        styles = {(f["font"], f["size"], f["color"]) for f in frs}
        if len(styles) > 1:
            h.warning = (h.warning + "; " if h.warning else "") + "các dòng khác font/cỡ"
        hits.append(h)
    return hits


def find_hits(page: fitz.Page, needle: str, cmap: "_CharMap | None" = None) -> list[Hit]:
    """Tìm chữ BẤT KÈP vị trí: ghép glyph thô -> NFKD -> map ngược về rect từng dòng.

    search_for() thuần chết ở 3 ca tiếng Việt thật: (1) file lưu dấu NFD còn
    người dùng gõ NFC; (2) cụm từ bị word-wrap sang 2 dòng; (3) kerning tách
    mảnh ký tự. Bộ này tự ghép lại từ rawdict nên bắt được cả ba.
    """
    cmap = cmap or _CharMap(page)
    hits = []
    for m in cmap.matches(needle):
        frs = cmap.fragments(m)
        if not frs:
            continue
        f0 = frs[0]
        if f0["rect"].width < 1.0 or f0["rect"].height < 1.0:
            hits.append(Hit(page.number, f0["rect"], f0["baseline"], needle, 0.0,
                            (0, 0, 0), "?", warning="rect suy biến — PDF có ma trận text "
                            "bất thường (thường do export từ Sheets/Slides)."))
            continue
        h = Hit(page.number, f0["rect"], f0["baseline"], needle, f0["size"],
                f0["color"], f0["font"], room=cmap.room_after(f0, m),
                fragments=frs)
        if len(frs) > 1:
            h.warning = f"cụm từ nằm trên {len(frs)} dòng"
        styles = {(f["font"], f["size"], f["color"]) for f in frs}
        if len(styles) > 1:
            h.warning = (h.warning + "; " if h.warning else "") + \
                "các dòng khác font/cỡ — chữ mới dùng style dòng đầu"
        if m.get("squish"):
            h.warning = (h.warning + "; " if h.warning else "") + \
                "khớp khi bỏ khoảng trắng (chữ bị tách mảnh trong file)"
        hits.append(h)
    if hits:
        return hits

    # Fallback cuối: search_for() — cho file ToUnicode hỏng (glyph không đọc ra ký tự)
    for rect in page.search_for(needle):
        if rect.width < 1.0 or rect.height < 1.0:
            hits.append(Hit(page.number, rect, (rect.x0, rect.y1), needle, 0.0,
                            (0, 0, 0), "?", warning="rect suy biến — PDF có ma trận "
                            "text bất thường (thường do export từ Sheets/Slides)."))
            continue
        hits.append(Hit(page.number, rect, (rect.x0, rect.y1 - rect.height * 0.2),
                        needle, 0.0, (0, 0, 0), "?",
                        warning="không đọc được style chữ này (ToUnicode lỗi?) — "
                        "đã dùng search_for, cần kiểm tra kết quả"))
    return hits


# ------------------------------------------------------------- chọn font

def resolve_font(pdf_font: str, replace_text: str,
                 explicit: str | None = None) -> dict:
    """Trả {file, builtin, note, ok}. ok=False nghĩa là chữ mới sẽ dễ lộ."""
    if explicit:
        # File chỉ định mà không tồn tại -> ok=False (veto ở tầng kế), KHÔNG
        # raise: trong server/CLI, SystemExit sẽ giết cả tiến trình.
        exists = bool(explicit) and Path(explicit).exists()
        return {"file": explicit if exists else None, "builtin": None,
                "ok": exists, "note": "font do người dùng chọn" if exists
                else f"không tìm thấy file font được chọn ({explicit})"}

    latin1 = _cp1252_safe(replace_text)
    builtin = _BASE14.get(_norm(pdf_font))
    if builtin and latin1:
        # font dựng sẵn == font gốc từng pixel, không có gì để lộ
        return {"file": None, "builtin": builtin, "ok": True,
                "note": f"dùng font chuẩn PDF '{builtin}' (giống hệt bản gốc)"}

    fam = re.sub(r"^[A-Z]{6}\+", "", pdf_font or "")
    fam = re.sub(r"(PS|MT|Unicode)", "", fam, flags=re.I)
    fam = re.sub(r"(Bold|Italic|Light|Medium|SemiBold|ExtraBold|Black|Thin|"
                 r"Roman|Book|Regular|Pro)$", "", fam, flags=re.I).strip()
    query = _ALIASES.get(_norm(fam), re.sub(r"[-_]+", " ", fam)).strip()
    if not query:
        return {"file": None, "builtin": None, "ok": False,
                "note": "không suy ra được họ font từ tên trong PDF"}

    bold, italic = _style_of(pdf_font)
    spec = query + (":bold" if bold else "") + (":italic" if italic else "")
    file_, fam_out, sty_out = _fc_match(spec)
    exact = file_ and _norm(query) in (_norm(fam_out), _norm(fam_out).replace(" ", "")) \
        or (file_ and _norm(fam_out).replace(" ", "") == _norm(query).replace(" ", ""))
    if exact:
        return {"file": file_, "builtin": None, "ok": True,
                "note": f"khớp font gốc: {fam_out} / {sty_out}"}

    twin = _METRIC_TWINS.get(query.strip().lower())
    if twin:
        t_file, t_fam, _ = _fc_match(twin + (":bold" if bold else "")
                                     + (":italic" if italic else ""))
        if t_file and _norm(t_fam).replace(" ", "") == _norm(twin).replace(" ", ""):
            return {"file": t_file, "builtin": None, "ok": True,
                    "note": f"'{query}' không có trên máy — dùng bản cùng số đo "
                            f"'{t_fam}' (khó nhận ra bằng mắt)"}

    return {"file": file_ or None, "builtin": None, "ok": False,
            "note": f"CẢNH BÁO: không có font '{query}' trên máy"
                    f"{' (chữ mới có dấu tiếng Việt nên font chuẩn PDF không vẽ được)' if builtin and not latin1 else ''}"
                    f" — chữ mới sẽ khác font gốc"}


def _missing_glyphs(font_file: str | None, text: str) -> list:
    if not font_file:
        return []
    try:
        font = fitz.Font(fontfile=font_file)
    except Exception:
        return []
    return sorted({c for c in text if c.strip() and not font.has_glyph(ord(c))})


# --------------------------------------------------------------- sửa file

def _page_is_heavy(doc) -> bool:
    """Ước lượng 'auto': đo độ dài content stream trang 1 — file AI/PS export
    (hàng chục MB một trang) thì rawdict đầy đủ mất 15-22s -> dùng flags=3."""
    try:
        c = doc[0].read_contents()
        return c is not None and len(c) > 2_000_000
    except Exception:
        return False


def _plan_cid(doc, page, h: Hit, repl: str) -> bool:
    """CHÂN THÀNH 1: thử kế hoạch vá-in-place CID cho hit. True nếu MỌI fragment
    của hit dựng lại được bằng font gốc và chữ thay đủ glyph.
    PLAN (dry) và ghi (commit) phải quét stream 2 lần riêng — sau khi ghi frag
    đầu, offset các lệnh sau thay đổi."""
    if h.fragments:
        frags = [f for f in h.fragments if f["text"].strip()]
    else:
        frags = [{"text": h.text, "font": h.font}]
    if not frags or any(not f.get("text", "").strip() for f in frags):
        return False
    if len(frags) > 1:
        return False          # vá từng mảnh sẽ lặp chữ thay ở mỗi mảnh
    at = (fitz.Rect(frags[0].get("rect", h.rect)), frags[0].get("baseline", h.baseline))
    plans = []
    for f in frags:
        ft = f["text"].strip()
        if ft == repl.strip():
            plans.append((None, ft, None))          # NOOP: để nguyên, không đụng stream
            continue
        cid = cid_reuse.font_cid_map(doc, page, f["font"])
        if cid is None:
            return False
        miss = cid_reuse.missing_chars(cid, repl)
        if miss:
            h.cid_miss = miss
            return False
        ok, _note = cid_reuse.patch_in_place(doc, page, cid, ft, repl, dry=True, at=at)
        if not ok:
            return False
        plans.append((cid, ft, at))
    h.cid_plan = plans
    return True


def _apply_cid(doc, page, h: Hit, repl: str) -> bool:
    """CHÂN THÀNH 2: ghi thật các vá CID của hit. Mỗi lần ghi làm đổi offset
    -> patch_in_place tự quét lại stream từ đầu. Fragment NOOP (cid=None): bỏ."""
    for cid, ftext, at in h.cid_plan:
        if cid is None:
            continue
        ok, _ = cid_reuse.patch_in_place(doc, page, cid, ftext, repl, at=at)
        if not ok:
            return False
    return True


_MUPDF_LOCK = threading.Lock()   # PyMuPDF không an toàn đa luồng


def edit_pdf_bytes(*args, **kwargs) -> EditResult:
    with _MUPDF_LOCK:
        return _edit_pdf_bytes(*args, **kwargs)


def _edit_pdf_bytes(data: bytes, rules: list, pages: str | None = None,
                   shrink: bool = True, dry_run: bool = False,
                   fast: "bool | str" = "auto") -> EditResult:
    """rules: [{"find","replace","font_file"?}] -> EditResult(pdf|None, report)."""
    if not isinstance(rules, list) or not rules:
        raise ValueError("Cần ít nhất 1 cặp từ tìm/thay")
    if len(rules) > MAX_RULES:
        raise ValueError(f"Tối đa {MAX_RULES} quy tắc mỗi lần")
    for r in rules:
        if not isinstance(r, dict):
            raise ValueError("Mỗi quy tắc phải là {find/rect, replace}")
        if not (r.get("find") or "").strip() and not r.get("rect"):
            raise ValueError("Mỗi quy tắc cần 'find' hoặc ô 'rect' không rỗng")
        if not str(r.get("replace", "")).strip():
            if not dry_run:
                raise ValueError("'replace' không được rỗng (muốn xóa chữ thì dùng tool Xóa trang)")
            # preview (dry_run) được phép replace rỗng: người dùng chỉ muốn xem
            # ô chụp trúng những chữ nào.

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise ValueError("File không phải PDF hợp lệ")
    if doc.needs_pass:
        return EditResult(report={"error": "File PDF đang được bảo vệ bằng mật khẩu"})

    wanted = _page_set(pages, doc.page_count)
    report = {"changes": 0, "total_hits": 0, "rules": [], "warnings": []}
    fonts: dict[str, dict] = {}
    out = EditResult(report=report)

    fast_mode = fast if fast != "auto" else (doc.page_count >= 3 or _page_is_heavy(doc))
    # ===== PHA 1: KẾ HOẠCH — đọc toàn bộ, KHÔNG sửa gì =====
    # Veto toàn cục: một rule có font không khớp sẽ chặn CẢ lệnh (file một nửa
    # sửa một nửa nguyên còn tệ hơn không sửa — người dùng không phát hiện ra).
    plans: list[dict] = []          # {rule, rr, actions:[(pno, [hits])]}
    veto: list[str] = []
    cmaps: dict = {}                # cache theo trang, sống đúng 1 lần gọi
    taken: dict = {}                # pno -> rect các chỗ đã có quy tắc nhận sửa
    for ridx, rule in enumerate(rules):
        find = rule.get("find") or ""
        repl = str(rule.get("replace", ""))
        rect_arr = rule.get("rect")
        rr = {"find": find, "replace": repl, "hits": [], "fonts": {},
              "mode": "rect" if rect_arr else "find"}
        if rect_arr:
            rr["rect"] = rect_arr
        plan = {"rule": rule, "rr": rr, "actions": []}
        want_pno = None if rule.get("page") is None else int(rule["page"]) - 1
        for pno in wanted:
            if want_pno is not None and pno != want_pno:
                continue
            page = doc[pno]
            if pno not in cmaps:
                cmaps[pno] = _CharMap(page, fast=fast_mode)
            cmap = cmaps[pno]
            if rect_arr:
                r_ = fitz.Rect(*rect_arr)
                r_.x0, r_.x1 = sorted((r_.x0, r_.x1)); r_.y0, r_.y1 = sorted((r_.y0, r_.y1))
                r_ = r_ * page.derotation_matrix   # UI gửi tọa độ trang ĐÃ xoay
                hits = hit_from_rect(page, r_, cmap=cmap)
                # HỢP NHẤT: 1 ô = 1 lần ghi chữ thay. Ô chụp nhiều cụm rời nhau
                # mà không gộp thì replace bị lặp lại ở từng cụm (chữ đè chữ).
                if len(hits) > 1:
                    base = max(hits, key=lambda x: x.rect.get_area())
                    for extra in hits:
                        if extra is base:
                            continue
                        base.fragments += extra.fragments
                        base.text_in_rect = " | ".join(
                            [t for t in (base.text_in_rect, extra.text_in_rect) if t])
                        base.rect |= extra.rect
                    base.warning = ((base.warning + "; ") if base.warning else "") + \
                        ("ô chụp " + str(len(hits)) + " cụm rời — gộp thành 1 chỗ sửa"
                         " ở cụm lớn nhất; kéo ô hẹp hơn nếu muốn sửa riêng từng cụm")
                    hits = [base]
                if not hits:
                    msg = (f"trang {pno+1}: ô được chọn không có chữ nào — "
                           f"hãy kéo ô phủ trúng dòng chữ")
                    report["warnings"].append(msg)
                    veto.append(msg)
            else:
                hits = find_hits(page, find, cmap=cmap)
            good = []
            for h in hits:
                if h.size == 0.0:
                    report["warnings"].append(f"trang {pno+1}: {h.warning}")
                    rr["hits"].append(_hit_json(h, pno))
                    continue
                good.append(h)
                boxes = [fitz.Rect(f["rect"]) for f in h.fragments] or [fitz.Rect(h.rect)]
                if any((b & t).get_area() > 0.5 * min(b.get_area(), t.get_area())
                       for b in boxes for t in taken.get(pno, []) if not (b & t).is_empty):
                    msg = f"trang {pno+1}: hai ô/quy tắc cùng sửa một chỗ — xóa bớt một"
                    report["warnings"].append(msg)
                    veto.append(msg)
                taken.setdefault(pno, []).extend(boxes)
                if any(f.get("tilted") for f in h.fragments):
                    msg = f"trang {pno+1}: chữ xoay dọc/nghiêng chưa sửa được"
                    report["warnings"].append(msg)
                    veto.append(msg)
                    rr["hits"].append(_hit_json(h, pno))
                    continue
                # --- ĐƯỜNG ƯU TIÊN 1: CID-reuse — in lại bằng CHÍNH font gốc
                # của tài liệu, không cần file font trên máy ---
                if not rule.get("font_file") and _plan_cid(doc, page, h, repl):
                    info = {"file": None, "builtin": None, "ok": True,
                            "cid_reuse": True,
                            "note": "in lại bằng chính font gốc của tài liệu",
                            "metric_drift": None, "missing_glyphs": []}
                    fonts[h.font] = info
                    rr["fonts"][h.font] = dict(info)
                    rr["hits"].append(_hit_json(h, pno))
                    continue
                if h.font not in fonts or fonts[h.font].get("cid_reuse"):
                    # hit khác cùng font nhưng không đi CID được -> phải có
                    # thông số font máy thật (đừng dùng info CID file=None)
                    fonts[h.font] = resolve_font(h.font, repl, rule.get("font_file"))
                info = h.font_info = fonts[h.font]
                miss = _missing_glyphs(info["file"], repl)
                drift = _metric_drift(info, h)
                rr["fonts"][h.font] = {**{k: info[k] for k in ("file", "builtin", "ok", "note")},
                                       "metric_drift": drift, "missing_glyphs": miss}
                if not info["ok"]:
                    extra = (f" (font gốc chưa từng in: {' '.join(h.cid_miss)})"
                             if h.cid_miss else "")
                    msg = f"trang {pno+1}: {info['note']}{extra}"
                    report["warnings"].append(msg)
                    veto.append(msg)
                if miss:
                    msg = (f"trang {pno+1}: font thay thiếu ký tự {' '.join(miss)} "
                           f"— sẽ hiện ô vuông")
                    report["warnings"].append(msg)
                    veto.append(msg)
                elif drift and abs(drift - 1) > DRIFT_TOLERANCE:
                    report["warnings"].append(
                        f"trang {pno+1}: font thay thế lệch số đo {round((drift-1)*100,1)}% "
                        f"so với gốc — chữ mới sẽ dài/ngắn hơn thấy được")
                rr["hits"].append(_hit_json(h, pno, drift, miss))
            if good:
                plan["actions"].append((pno, good))
        report["total_hits"] += len(rr["hits"])
        report["rules"].append(rr)
        plans.append(plan)

    if not dry_run:
        if veto:
            out.report["error"] = ("Không sửa: " + veto[0] +
                                   (" (và các cảnh báo font khác)" if len(veto) > 1 else "") +
                                   "." + (" Hãy cung cấp file font gốc (.ttf/.otf) rồi thử lại."
                                          if "font" in veto[0].lower() else ""))
            doc.close()
            return out
        # ===== PHA 2: GHI — mọi thứ đã được duyệt, redact + đặt chữ mới =====
        jobs = [(pno, h, str(plan["rule"].get("replace", "")))
                for plan in plans for pno, good in plan["actions"] for h in good]
        report["changes"] = len(jobs)
        rest: dict = {}
        # phải -> trái: vá chỗ bên phải trước không làm lệch chỗ bên trái
        for pno, h, repl in sorted(jobs, key=lambda x: (x[0], -x[1].baseline[0])):
            if not h.cid_plan:
                rest.setdefault(pno, []).append((h, repl))
            elif not _apply_cid(doc, doc[pno], h, repl):
                out.report["error"] = (f"Không sửa: trang {pno+1}: không ghi lại được bằng "
                                       f"font gốc tại '{h.text}'. Hãy sửa từng ô một.")
                doc.close()
                return out
        for pno, items in rest.items():
            report["warnings"].extend(
                _redact_and_write(doc, doc[pno], items, fonts, shrink))

    if dry_run:
        doc.close()
        return out
    doc.subset_fonts()
    out.pdf = doc.tobytes(garbage=4, deflate=True, clean=True)
    doc.close()
    return out


def _redact_and_write(doc, page, items: list, fonts: dict, shrink: bool) -> list:
    notes = []
    hits = [h for h, _ in items]
    for h in hits:
        # redact MỌI dòng của cụm khớp còn lại (hit đa dòng có fragments từng dòng)
        for fr in (h.fragments or [{"rect": h.rect}]):
            page.add_redact_annot(fr["rect"])
    # text=PDF_REDACT_TEXT_REMOVE (0) mới là XÓA chữ. Các hằng REMOVE_INVISIBLE(=2)/NONE
    # nghĩa là GIỮ chữ -> đặt sai là chữ cũ còn nguyên, chữ mới đè lên thành chữ chồng.
    # images/graphics=NONE: không phá ảnh, đường kẻ, khung bảng quanh chữ.
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                          graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)

    for h, replace in items:
        if len(h.fragments) > 1:
            notes.append(f"trang {page.number+1}: chữ gốc trải {len(h.fragments)} dòng — "
                         f"đã xóa đủ các dòng, chữ mới đặt ở dòng đầu "
                         f"(PDF không tự dồn dòng, dòng sau sẽ trống)")
        # "Giữ nguyên hình thái gốc": người dùng gõ NFC ('ễ' 1 ký tự) nhưng file
        # lưu NFD ('e'+'ˆ'+'̣' tổ hợp) — thay bằng đúng chữ của nó mà vẫn render
        # theo bản gõ thì dấu sẽ lệch sub-pixel. Normalized-bằng-nhau -> chèn
        # NGUYÊN VĂN bản gốc của file (0 pixel khác biệt, idempotent thật sự).
        text = replace
        fr0 = h.fragments[0] if len(h.fragments) == 1 else None
        if fr0 and _norm_char(fr0["text"]) == _norm_char(replace):
            text = fr0["text"]
        info = h.font_info
        kw = {"fontsize": h.size, "color": h.color, "render_mode": 0}
        if info["builtin"]:
            kw["fontname"] = info["builtin"]
            measurer = lambda t, s: fitz.get_text_length(t, fontname=info["builtin"], fontsize=s)
        elif info["file"]:
            kw.update(fontname=f"edit{len(fonts)}", fontfile=info["file"])
            font_obj = fitz.Font(fontfile=info["file"])
            measurer = lambda t, s, f=font_obj: f.text_length(t, s)
        else:
            kw["fontname"] = "helv"
            measurer = lambda t, s: fitz.get_text_length(t, fontname="helv", fontsize=s)
            notes.append(f"trang {page.number+1}: không tìm được font phù hợp -> "
                         f"chữ mới sẽ khác font gốc")

        width = measurer(text, h.size)
        if shrink and h.room > 0 and width > h.room + 0.5:
            new_size = round(h.size * h.room / width, 2)
            kw["fontsize"] = new_size
            width = measurer(text, new_size)
            notes.append(f"trang {page.number+1}: thu nhỏ chữ {h.size} -> {new_size} "
                         f"để vừa chỗ trống (khác cỡ gốc)")
        if width > h.room + 0.5:
            notes.append(f"trang {page.number+1}: chữ mới dài hơn chỗ trống "
                         f"{round(width - h.room, 1)}pt -> sẽ đè chữ kế tiếp "
                         f"(PDF không tự dồn dòng)")
        page.insert_text(fitz.Point(*h.baseline), text, **kw)
    return notes


def _metric_drift(info: dict, h: Hit) -> float | None:
    """Rộng(chữ gốc bằng font thay thế) / rộng(chữ gốc thật trong PDF). 1.0 = hoàn hảo.

    Đo theo FRAGMENT ĐẦU TIÊN — cặp text/rect phải cùng một dòng, nếu không cụm
    đa dòng sẽ cho số lệch giả tạo (text 2 dòng / rect 1 dòng).
    """
    fr = (h.fragments or [{}])[0]
    text = fr.get("text") or h.text
    width = fitz.Rect(fr["rect"]).width if fr.get("rect") else h.rect.width
    if not info.get("file") or width <= 0:
        return None
    try:
        return round(fitz.Font(fontfile=info["file"]).text_length(text, h.size)
                     / width, 4)
    except Exception:
        return None


def _hit_json(h: Hit, pno: int, drift=None, missing=None) -> dict:
    return {"page": pno + 1, "text": h.text, "text_in_rect": h.text_in_rect or None,
            "bbox": [round(v, 2) for v in tuple(h.rect)],
            "size": h.size, "color": [round(c, 3) for c in h.color],
            "font": h.font, "baseline": [round(v, 2) for v in h.baseline],
            "room_pt": round(h.room, 1),
            "metric_drift": drift, "missing_glyphs": missing or [],
            "warning": h.warning}


def _page_set(spec: str | None, count: int) -> list:
    if not spec:
        return list(range(count))
    out: set = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out |= set(range(int(a or 1) - 1, int(b or count)))
        else:
            out.add(int(part) - 1)
    return sorted(p for p in out if 0 <= p < count)
