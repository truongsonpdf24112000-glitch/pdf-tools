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
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz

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


@dataclass
class EditResult:
    pdf: bytes | None = None
    report: dict = field(default_factory=dict)


# ---------------------------------------------------------------- dò chữ

def _chars_x1(page, rect, spans) -> float:
    """Chỗ trống từ đầu chữ cũ tới GLYPH kế tiếp cùng dòng.

    Phải đo theo glyph, KHÔNG theo bbox span: span có thể dài nguyên dòng,
    thu nhỏ chữ theo bbox span thì chữ mới đè lên chữ phía sau.
    """
    y0, y1 = rect.y0 - 1, rect.y1 + 1
    nxt = page.rect.x1 - 20.0
    for span in spans:
        for ch in span.get("chars", []):
            if ch["bbox"][1] < y1 and ch["bbox"][3] > y0 and ch["bbox"][0] >= rect.x1 - 0.5:
                nxt = min(nxt, ch["bbox"][0])
    return max(0.0, nxt - rect.x0)


def _overlaps(span, rect) -> bool:
    b = fitz.Rect(span["bbox"])
    if b.y1 < rect.y0 + 1 or b.y0 > rect.y1 - 1:
        return False
    return min(b.x1, rect.x1) - max(b.x0, rect.x0) > 0.5


def find_hits(page: fitz.Page, needle: str) -> list[Hit]:
    spans = []
    for block in page.get_text("rawdict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                span["text"] = "".join(c["c"] for c in span.get("chars", []))
                spans.append(span)

    hits = []
    for rect in page.search_for(needle):
        if rect.width < 1.0 or rect.height < 1.0:
            # PDF export từ Google Sheets/Slides nhét text trong XObject có ma trận
            # co cực nhỏ (Tf 0.016 + cm 232257) -> rect suy biến, redaction vô hiệu.
            hits.append(Hit(page.number, rect, (rect.x0, rect.y1), needle, 0.0,
                            (0, 0, 0), "?", warning="rect suy biến — PDF có ma trận text "
                            "bất thường (thường do export từ Sheets/Slides)."))
            continue
        cand = [s for s in spans if _overlaps(s, rect)]
        if not cand:
            hits.append(Hit(page.number, rect, (rect.x0, rect.y1), needle, 0.0,
                            (0, 0, 0), "?", warning="không đọc được style chữ này"))
            continue
        span = max(cand, key=lambda s: min(fitz.Rect(s["bbox"]).x1, rect.x1)
                   - max(fitz.Rect(s["bbox"]).x0, rect.x0))
        hit = Hit(page.number, rect, (rect.x0, span["origin"][1]), needle,
                  round(span["size"], 3), _int_to_rgb(span["color"]), span["font"],
                  room=_chars_x1(page, rect, cand))
        if len(cand) > 1:
            hit.warning = "chữ vắt qua nhiều span (kiểu chữ có thể đổi giữa chừng)"
        hits.append(hit)
    return hits


# ------------------------------------------------------------- chọn font

def resolve_font(pdf_font: str, replace_text: str,
                 explicit: str | None = None) -> dict:
    """Trả {file, builtin, note, ok}. ok=False nghĩa là chữ mới sẽ dễ lộ."""
    if explicit:
        exists = Path(explicit).exists()
        return {"file": explicit if exists else None, "builtin": None,
                "ok": exists, "note": "font do người dùng chọn" if exists
                else "không tìm thấy file font đã chọn"}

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

def edit_pdf_bytes(data: bytes, rules: list, pages: str | None = None,
                   shrink: bool = True, dry_run: bool = False) -> EditResult:
    """rules: [{"find","replace","font_file"?}] -> EditResult(pdf|None, report)."""
    if not isinstance(rules, list) or not rules:
        raise ValueError("Cần ít nhất 1 cặp từ tìm/thay")
    if len(rules) > MAX_RULES:
        raise ValueError(f"Tối đa {MAX_RULES} quy tắc mỗi lần")
    for r in rules:
        if not isinstance(r, dict) or not (r.get("find") or "").strip():
            raise ValueError("Mỗi quy tắc cần 'find' không rỗng")
        if not str(r.get("replace", "")).strip():
            raise ValueError("'replace' không được rỗng (muốn xóa chữ thì dùng tool Xóa trang)")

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

    for rule in rules:
        find, repl = rule["find"], str(rule.get("replace", ""))
        rr = {"find": find, "replace": repl, "hits": [], "fonts": {}}
        for pno in wanted:
            page = doc[pno]
            hits = find_hits(page, find)
            good = []
            for h in hits:
                if h.size == 0.0:
                    report["warnings"].append(f"trang {pno+1}: {h.warning}")
                    rr["hits"].append(_hit_json(h, pno))
                    continue
                good.append(h)
                if h.font not in fonts:
                    fonts[h.font] = resolve_font(h.font, repl, rule.get("font_file"))
                info = fonts[h.font]
                drift = _metric_drift(info, h)
                rr["fonts"][h.font] = {**{k: info[k] for k in ("file", "builtin", "ok", "note")},
                                       "metric_drift": drift,
                                       "missing_glyphs": _missing_glyphs(info["file"], repl)}
                if not info["ok"]:
                    report["warnings"].append(f"trang {pno+1}: {info['note']}")
                elif drift and abs(drift - 1) > DRIFT_TOLERANCE:
                    report["warnings"].append(
                        f"trang {pno+1}: font thay thế lệch số đo {round((drift-1)*100,1)}% "
                        f"so với gốc — chữ mới sẽ dài/ngắn hơn thấy được")
                rr["hits"].append(_hit_json(h, pno, drift, _missing_glyphs(info["file"], repl)))
            if good and not dry_run:
                report["changes"] += len(good)
                for n in _redact_and_write(page, good, repl, fonts, shrink):
                    report["warnings"].append(n)
        report["total_hits"] += len(rr["hits"])
        report["rules"].append(rr)

    if dry_run:
        doc.close()
        return out

    doc.subset_fonts()
    out.pdf = doc.tobytes(garbage=4, deflate=True, clean=True)
    doc.close()
    return out


def _redact_and_write(page, hits: list, replace: str, fonts: dict, shrink: bool) -> list:
    notes = []
    for h in hits:
        page.add_redact_annot(h.rect)
    # text=PDF_REDACT_TEXT_REMOVE (0) mới là XÓA chữ. Các hằng REMOVE_INVISIBLE(=2)/NONE
    # nghĩa là GIỮ chữ -> đặt sai là chữ cũ còn nguyên, chữ mới đè lên thành chữ chồng.
    # images/graphics=NONE: không phá ảnh, đường kẻ, khung bảng quanh chữ.
    page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE,
                          graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                          text=fitz.PDF_REDACT_TEXT_REMOVE)

    for h in hits:
        info = fonts[h.font]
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

        width = measurer(replace, h.size)
        if shrink and h.room > 0 and width > h.room + 0.5:
            new_size = round(h.size * h.room / width, 2)
            kw["fontsize"] = new_size
            width = measurer(replace, new_size)
            notes.append(f"trang {page.number+1}: thu nhỏ chữ {h.size} -> {new_size} "
                         f"để vừa chỗ trống (khác cỡ gốc)")
        if width > h.room + 0.5:
            notes.append(f"trang {page.number+1}: chữ mới dài hơn chỗ trống "
                         f"{round(width - h.room, 1)}pt -> sẽ đè chữ kế tiếp "
                         f"(PDF không tự dồn dòng)")
        page.insert_text(fitz.Point(*h.baseline), replace, **kw)
    return notes


def _metric_drift(info: dict, h: Hit) -> float | None:
    """Rộng(chữ gốc bằng font thay thế) / rộng(chữ gốc thật trong PDF). 1.0 = hoàn hảo."""
    if not info.get("file") or h.rect.width <= 0:
        return None
    try:
        return round(fitz.Font(fontfile=info["file"]).text_length(h.text, h.size)
                     / h.rect.width, 4)
    except Exception:
        return None


def _hit_json(h: Hit, pno: int, drift=None, missing=None) -> dict:
    return {"page": pno + 1, "text": h.text,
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
