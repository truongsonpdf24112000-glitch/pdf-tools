"""CID-reuse — sửa chữ IN-PLACE trong content stream, dùng lại chính glyph của
tài liệu (không redact + viết font mới, không cần file font trên máy).

Vì sao tồn tại: PDF lưu chữ dạng ánh xạ code->glyph; mọi font nhúng kèm bảng
ToUnicode (code->unicode). Đảo bảng này được unicode->code — muốn in lại chữ
nào mà TÀI LIỆU TỪNG IN chỉ cần đúng font nhúng. Nét chữ nguyên bản 100%, kể
cả font thương mại (Gilroy, Century) hay file AI/PS mà chữ chỉ là đường CLIP
cho ảnh (render mode 7) — kiểu redact+insert_text KHÔNG thể giống.

Vì sao bắt buộc vá tại chỗ (kiểm chứng trên chứng nhận GAFO 17/09/2026):
  - AI/PS export đặt từng glyph bằng ma trận KÉO GIÃN bất đẳng hướng
    (`Tf 1` + `Tm .0163 0 0 .02287 e f`); dựng lại bằng insert_text size đều
    -> lệch độ đậm ~33% dù thay chữ bằng CHÍNH NÓ (7.012 px khác).
  - Font CFF subset không có /W -> advance 1000/em sai bét; advance thật nằm ở
    khoảng cách Tm giữa các glyph.
  - Frag ghi sau redact nằm NGOÀI cụm q..Q gốc: với file clip-to-image (Tr 7)
    chữ mới vô hình hoàn toàn.

Mọi tình huống lạ -> (False, lý do): engine rơi về đường tìm font trên máy.
Không bao giờ im lặng làm hỏng.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

_MAT = r"[-\d.eE+]+(?:\s+[-\d.eE+]+){5}"
_MASTER = re.compile(
    r"/(?P<res>\w+)\s+(?P<tf>[\d.]+)\s+Tf(?![a-zA-Z])"
    r"|(?P<tr>\d+)\s+Tr(?![a-z])"
    r"|(?P<tm>" + _MAT + r")\s+Tm(?![a-z])"
    r"|(?P<td>[-\d.eE+]+\s+[-\d.eE+]+)\s+TD(?![a-z])"
    r"|(?P<arr>\[[^\[\]]*\])\s*TJ(?![a-z])"
    r"|<(?P<hex>[0-9A-Fa-f]+)>\s*Tj(?![a-zA-Z])")
_STATE = re.compile(r"\b(?P<tok>q|Q)\b|(?P<cm>" + _MAT + r")\s+cm")


# ------------------------------------------------------------ bảng ToUnicode

def to_unicode_map(doc, xref: int) -> dict:
    """code -> unicode từ bảng ToUnicode (bfchar + cả 2 dạng bfrange)."""
    obj = doc.xref_object(xref)
    m = re.search(r"/ToUnicode\s+(\d+)\s+0\s+R", obj)
    if not m:
        return {}
    try:
        cm = doc.xref_stream(int(m.group(1))).decode("latin-1", "replace")
    except Exception:
        return {}
    out: dict[int, str] = {}
    for blk in re.findall(r"beginbfchar(.*?)endbfchar", cm, re.S):
        for a, b in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
            out[int(a, 16)] = "".join(
                chr(int(b[i:i + 4], 16)) for i in range(0, len(b), 4))
    for blk in re.findall(r"beginbfrange(.*?)endbfrange", cm, re.S):
        toks = re.findall(r"<([0-9A-Fa-f]+)>", blk)
        i = 0
        while i + 2 < len(toks):
            a, b, third = int(toks[i], 16), int(toks[i + 1], 16), toks[i + 2]
            if len(third) == 4:                        # 3 toán hạng: tăng đều
                for c in range(a, min(b, a + 65535) + 1):
                    out[c] = chr(int(third, 16) + (c - a))
                i += 3
            else:                                      # mảng mã tường minh
                n = b - a + 1
                codes = toks[i + 2:i + 2 + n]
                if len(codes) < n:
                    break
                for c, code in zip(range(a, b + 1), codes):
                    out[c] = "".join(chr(int(code[j:j + 4], 16))
                                     for j in range(0, len(code), 4))
                i += 2 + n
    return out


def font_cid_map(doc, page, base_font: str) -> dict | None:
    """{res, xref, u2c: {char: 'XXXX'}} của font nhúng trên trang.
    Chỉ nhận Type0/Identity-H (2 byte). QUAN TRỌNG: ToUnicode của PDF do MuPDF
    subset để lại khai báo ĐẦY đủ ngay cả khi glyph đã bị cắt khỏi font — phải
    đối chiếu buffer nhúng thật, nếu không chữ mới sẽ hiện ô vuông mà không
    phát hiện được. NGOẠI LỆ: ký tự khoảng trắng — glyph vốn RỖNG (0 nét) nên
    không kiểm live được; chỉ cần renderer advance đúng, nét lấy từ vị trí Tm."""
    want = re.sub(r"^[A-Z]{6}\+", "", base_font or "")
    for r in page.get_fonts(full=True):
        xref, base, res = r[0], r[3], r[4]
        if re.sub(r"^[A-Z]{6}\+", "", base) != want:
            continue
        obj = doc.xref_object(xref)
        if "/Type0" not in obj or "/Identity-H" not in obj:
            return None                      # font 1 byte — không đụng vào
        live = _live_codes(doc, xref, obj)
        if live is None:
            return None                      # không xác định được glyph thật
        u2c: dict[str, str] = {}
        for code, uni in to_unicode_map(doc, xref).items():
            if code in live or (uni and uni.strip() == ""):
                u2c.setdefault(uni, "%04X" % code)
        if not u2c:
            return None
        return {"res": res.lstrip("/"), "xref": xref, "u2c": u2c}
    return None


def _live_codes(doc, xref: int, type0_obj: str):
    """Tập code (CID) THỰC SỰ còn glyph trong buffer nhúng. None nếu không đọc
    được chắc chắn (caller sẽ từ chối đường CID — thà tìm font còn hơn tofu)."""
    m = re.search(r"/DescendantFonts\s*\[\s*(\d+)", type0_obj)
    if not m:
        return None
    dobj = doc.xref_object(int(m.group(1)))
    if re.search(r"/CIDToGIDMap\s*<<", dobj) or "stream" in dobj.lower():
        if "/Identity" not in dobj:
            return None                       # map tùy biến — quá phức tạp
    _n, _ft, ext, buf = doc.extract_font(xref)
    if not buf:
        return None
    try:
        if buf[:1] == b"\x01":                # CFF (CIDFontType0)
            import io as _io
            from fontTools.cffLib import CFFFontSet
            cff = CFFFontSet()
            cff.decompile(_io.BytesIO(buf), None)
            f = cff[cff.fontNames[0]]
            names = (list(f.charset.strings) if hasattr(f.charset, "strings")
                     else list(f.charset))
            cids = set()
            for nm in names:
                mm = re.fullmatch(r"cid(\d+)", str(nm))
                if mm:
                    cids.add(int(mm.group(1)))
            return cids or None
        if buf[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO"):  # TrueType/OpenType
            import io as _io
            from fontTools.ttLib import TTFont
            tt = TTFont(_io.BytesIO(buf), lazy=True)
            try:
                # MuPDF subset GIỮ NGUYÊN số glyph (chỉ cắt table + đổi cmap):
                # code CID -> GID qua CIDToGIDMap (thường identity), còn glyph
                # có nét thật khi numberOfContours > 0 (glyph rỗng = ô vuông).
                n = tt["maxp"].numGlyphs
                order = tt.getGlyphOrder()
                glyf = tt["glyf"]
                live = set()
                for gid in range(min(n, 65536)):
                    try:
                        gl = glyf[order[gid]]
                    except Exception:
                        continue
                    nc = getattr(gl, "numberOfContours", None)
                    if nc is None:                      # glyph composite
                        live.add(gid)
                    elif nc > 0:
                        live.add(gid)
                return live or None
            except Exception:
                return None
    except Exception:
        return None


def missing_chars(cid: dict, text: str) -> list:
    """Ký tự tài liệu CHƯA TỪNG in (không dựng lại được), kể cả dạng NFD."""
    miss = []
    for ch in set(text):
        if not ch.strip() or ch in cid["u2c"]:
            continue
        if all(p in cid["u2c"] for p in unicodedata.normalize("NFD", ch)):
            continue
        miss.append(ch)
    return sorted(miss)


def expand_codes(cid: dict, text: str):
    """text -> list mã 4-hex (ký tự ghép NFD nếu font lưu dấu tổ hợp).
    None nếu có ký tự thiếu."""
    out = []
    for ch in text:
        code = cid["u2c"].get(ch)
        if code:
            out.append(code.upper())
            continue
        seq = [cid["u2c"].get(p) for p in unicodedata.normalize("NFD", ch)]
        if all(seq):
            out.extend(s.upper() for s in seq)
        else:
            return None
    return out


# --------------------------------------------------------- content stream

class _Op:
    """Một lệnh vẽ glyph: font/tr/Tm + các mã hex, kèm vị trí trong stream."""
    __slots__ = ("res", "tf", "tr", "tm", "codes", "adjust", "start", "end")


def _split4(raw: str) -> list:
    """Tách một <hex...> dài của mảng TJ thành từng mã 4 ký tự (Identity-H).
    Chuỗi lẻ (SimpleFont/8-bit) trả nguyên -> caller sẽ loại vì len != 4."""
    raw = raw.upper()
    if len(raw) % 4:
        return [raw]
    return [raw[i:i + 4] for i in range(0, len(raw), 4)] or [raw]


def _parse_ops(body: str, off: int) -> list:
    ops = []
    res = tf = tr = tm = None
    for m in _MASTER.finditer(body):
        g = m.group
        if g("res"):
            res, tf = g("res"), g("tf")
        elif g("tr"):
            tr = g("tr")
        elif g("tm"):
            tm = g("tm")
        elif g("td"):
            # PyMuPDF rewrite sau redaction dùng 'x y TD' — tương đương
            # Tm identity ở đầu dòng text (line matrix = gốc BT)
            tm = "1 0 0 1 " + g("td")
        elif g("arr") is not None:
            if not (res and tm):
                continue
            inner = g("arr")
            codes = [c for raw in re.findall(r"<([0-9A-Fa-f]+)>", inner)
                     for c in _split4(raw)]
            if not codes or any(len(c) != 4 for c in codes):
                continue
            op = _Op()
            op.res, op.tf, op.tr, op.tm = res, tf, tr, tm
            op.codes = codes
            # số kerning giữa các <..> hoặc chuỗi () xen kẽ -> không an toàn
            op.adjust = bool(re.search(r"[-\d.]\s*\[|\(|\)\s*[-\d.]|\[-", inner))
            op.start, op.end = off + m.start("arr"), off + m.end()
            ops.append(op)
        elif g("hex") is not None:
            if not (res and tm):
                continue
            h = g("hex").upper()
            if len(h) != 4:
                continue
            op = _Op()
            op.res, op.tf, op.tr, op.tm = res, tf, tr, tm
            op.codes = [h]
            op.adjust = False
            # m.start() = vị trí dấu '<' (m.start('hex') là BÊN TRONG ngoặc —
            # dùng nó sẽ cắt mất '<' khi thay đoạn -> stream hỏng)
            op.start, op.end = off + m.start(), off + m.end()
            ops.append(op)
    return ops


def scan_glyph_ops(page) -> list:
    """Mọi lệnh glyph trên trang, theo thứ tự stream."""
    try:
        s = page.read_contents().decode("latin-1", "replace")
    except Exception:
        return []
    out = []
    for bm in re.finditer(r"BT[\s\S]*?ET", s):
        out.extend(_parse_ops(bm.group(0), bm.start()))
    return out


# ------------------------------------------------------------- vá tại chỗ

def _glyphs(page) -> Counter:
    return Counter((ch["c"], round(ch["origin"][0], 1), round(ch["origin"][1], 1))
                   for b in page.get_text("rawdict", flags=3)["blocks"]
                   for ln in b.get("lines", []) for sp in ln["spans"]
                   for ch in sp["chars"])


def _changed_at(before: Counter, after: Counter, at: tuple) -> bool:
    """Chỉ đúng khi mọi glyph đổi nằm trên dòng của ô, bắt đầu từ trong ô."""
    rect, base = at
    gone, new = before - after, after - before
    if not gone and not new:
        return False
    if any(abs(y - base[1]) > 1 or x < rect.x0 - 1 for _, x, y in [*gone, *new]):
        return False
    return min(x for _, x, _y in [*gone, *new]) <= rect.x1 + 0.5


def _commit(doc, page, old: str, full: str, dry: bool, at) -> bool:
    if at is None:
        return dry or _write_stream(doc, page, full)
    before = _glyphs(page)
    if not _write_stream(doc, page, full):
        return False
    ok = _changed_at(before, _glyphs(page), at)
    if dry or not ok:
        _write_stream(doc, page, old)
    return ok


def _fmt(v: float) -> str:
    out = "%.6g" % v
    return "0" if out.lstrip("-") == "0" else out


def _write_stream(doc, page, full: str):
    """Ghi stream ĐÃ NỐI hoàn chỉnh trở lại trang. read_contents() là phép nối
    MỌI /Contents — offset không tương ứng từng stream riêng, nên phải viết
    bản đầy đủ vào 1 xref rồi trỏ /Contents về đó."""
    tgts = page.get_contents()
    if len(tgts) == 1:
        doc.update_stream(tgts[0], full.encode("latin-1", "replace"),
                          new=1, compress=1)
        return True
    try:
        doc.update_stream(tgts[0], full.encode("latin-1", "replace"),
                          new=1, compress=1)
        page.set_contents(tgts[0])
        return True
    except Exception:
        return False


def patch_in_place(doc, page, cid: dict, frag_text: str, new_text: str,
                   ops: list | None = None, force: bool = False,
                   dry: bool = False, at: tuple | None = None) -> tuple:
    """Định vị đúng chuỗi lệnh gốc đang vẽ `frag_text` (font `cid`) trong
    content stream và thay mã bằng `new_text`, giữ nguyên style/Tm/màu.

    Trả (True, note) khi đã ghi vào doc (dry=True: chỉ tìm, không ghi),
    hoặc (False, lý do)."""
    if not frag_text or (frag_text == new_text and not force):
        return False, "không cần vá"
    want = expand_codes(cid, frag_text)
    codes_new = expand_codes(cid, new_text)
    if want is None:
        return False, "bản gốc có ký tự ngoài ToUnicode"
    if codes_new is None:
        return False, "thiếu glyph cho chữ mới"
    try:
        s = page.read_contents().decode("latin-1", "replace")
    except Exception:
        return False, "đọc content stream lỗi"
    ops = ops if ops is not None else scan_glyph_ops(page)
    res = cid["res"]

    for start in range(len(ops)):
        o0 = ops[start]
        if o0.res != res:
            continue
        # --- ưu tiên: want là một KHOANG của mảng mã trong 1 lệnh (Word hay
        # ghi cả dòng bằng một [<..>..] TJ — 'Công ty' nằm giữa mảng) ---
        if len(o0.codes) > 1:
            cu = o0.codes
            for k in range(len(cu) - len(want) + 1):
                if cu[k:k + len(want)] != want or o0.adjust:
                    continue      # kerning trong mảng: chưa dám sửa tại chỗ
                inner = cu[:k] + list(codes_new) + cu[k + len(want):]
                seg_new = "[" + "".join(f"<{c}>" for c in inner) + "] TJ"
                if _commit(doc, page, s, s[:o0.start] + seg_new + s[o0.end:], dry, at):
                    return True, "clone mảng một lệnh (kiểu Word/InDesign)"
            continue
        # --- nhiều lệnh, mỗi glyph một lệnh (AI/InDesign) ---
        run, got = [], []
        for i in range(start, len(ops)):
            o = ops[i]
            if o.res != res or len(o.codes) != 1:
                break
            run.append(o)
            got += o.codes
            if got == want:
                break
            if want[:len(got)] != got:
                break
        if got != want or not run:
            continue

        # ---------- mỗi glyph một lệnh, scale đồng nhất (AI/PS) ----------
        if True:
            tms = [[float(x) for x in o.tm.split()] for o in run]
            if any(t[:4] != tms[0][:4] for t in tms):
                continue
            # advance thật của TỪNG KÝ TỰ gốc = tx ký tự kế - tx nó (đơn vị cm)
            orig_chars = []            # ký tự tương ứng từng code trong want
            for ch in frag_text:
                cs = expand_codes(cid, ch) or []
                orig_chars.extend([ch] * len(cs))
            adv: dict[str, list] = {}
            for i in range(len(run) - 1):
                adv.setdefault(orig_chars[i], []).append(tms[i + 1][4] - tms[i][4])
            flat = [v for vv in adv.values() for v in vv] or [1.0]
            med = sum(flat) / len(flat)
            a, b, c, d, e0, f0 = tms[0]
            o0 = run[0]
            tr = f" {o0.tr} Tr" if o0.tr else ""
            chars_new = []
            for ch in new_text:
                chars_new.extend([ch] * len(expand_codes(cid, ch) or []))
            same_n = len(codes_new) == len(run)
            pieces, x = [], e0
            if same_n:
                # cùng số glyph -> giữ NGUYÊN VĂN Tm gốc từng lệnh:
                # idempotent tuyệt đối + kerning gốc y nguyên
                for i, code in enumerate(codes_new):
                    pieces.append(f"/{res} {o0.tf} Tf{tr} {run[i].tm} Tm "
                                  f"<{code}> Tj")
            else:
                # độ dài đổi -> Tm TUYỆT ĐỐI với tx tích lũy bằng advance của
                # CHÍNH ký tự đi trước nó (đo từ tài liệu; đơn vị e của Tm gốc
                # nên không phải đổi đơn vị). KHÔNG dùng TD: Td/TD nhân tx với
                # thành phần a của matrix -> file co giãn sẽ sai bét.
                for i, code in enumerate(codes_new):
                    pieces.append(f"/{res} {o0.tf} Tf{tr} {_fmt(a)} {_fmt(b)} "
                                  f"{_fmt(c)} {_fmt(d)} {_fmt(x)} {_fmt(f0)} Tm "
                                  f"<{code}> Tj")
                    ch = chars_new[i] if i < len(chars_new) else None
                    x += sum(adv[ch]) / len(adv[ch]) if ch in adv else med
            seg_new = "".join(pieces)
            if _commit(doc, page, s, s[:o0.start] + seg_new + s[run[-1].end:], dry, at):
                return True, "clone từng glyph theo ma trận gốc (kiểu AI/PS)"
    return False, "không thấy chuỗi gốc đúng vị trí trong content stream"
