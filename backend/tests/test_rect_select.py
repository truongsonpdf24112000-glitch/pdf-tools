"""RED tests: (1) chọn vùng bằng hình chữ nhật, (2) cmap nhanh cho file nặng."""

import io

import pymupdf as fitz
import pytest

from edit_text import _CharMap, edit_pdf_bytes, find_hits, hit_from_rect

FV = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _doc_with(lines):
    doc = fitz.open()
    page = doc.new_page()
    for i, t in enumerate(lines):
        page.insert_text((70, 100 + i * 16), t, fontname="dj", fontfile=FV, fontsize=12)
    return doc, page


class TestRectSelect:
    """Ca của sếp: tìm chuỗi không ổn -> kẻ ô chữ nhật, sửa gì nằm trong ô."""

    def test_rect_hits_the_text_inside(self):
        _, page = _doc_with(["HỘ KINH DOANH abc FOOD & HERBS", "dòng khác không liên quan"])
        rect = fitz.Rect(60, 88, 500, 106)        # bao dòng 1, chừa dòng 2
        hits = hit_from_rect(page, rect)
        assert len(hits) == 1
        h = hits[0]
        assert h.rect.width < 500 and h.rect.x0 == pytest.approx(70, abs=1)
        assert "HỘ KINH DOANH" in h.text_in_rect or "FOOD" in h.text_in_rect

    def test_rect_picks_only_glyphs_inside(self):
        # ô nằm giữa dòng: glyph ngoài ô không được đụng
        _, page = _doc_with(["Công ty TNHH Hà An phát triển"])
        f = fitz.Font(fontfile=FV)
        x_a = 70 + f.text_length("Công ty ", 12)          # bắt đầu 'TNHH'
        x_b = x_a + f.text_length("TNHH", 12)             # hết 'TNHH'
        hits = hit_from_rect(page, fitz.Rect(x_a + 1, 88, x_b - 1, 106))
        assert hits and hits[0].text_in_rect == "TNHH"

    def test_engine_rule_with_rect(self):
        doc, _ = _doc_with(["Tổng đại lý cấp một ABC", "không đụng"])
        b = io.BytesIO(); doc.subset_fonts(); doc.save(b, garbage=3, deflate=True)
        res = edit_pdf_bytes(b.getvalue(),
                             [{"rect": [180, 88, 320, 106], "replace": "XYZ"}])
        assert res.report["changes"] == 1, res.report
        t = fitz.open(stream=res.pdf, filetype="pdf")[0].get_text(sort=True)
        assert "XYZ" in t
        assert "không đụng" in t                          # dòng khác nguyên vẹn

    def test_rect_no_glyphs_errors_clean(self):
        doc, _ = _doc_with(["chỉ một dòng đây"])
        b = io.BytesIO(); doc.save(b)
        res = edit_pdf_bytes(b.getvalue(),
                             [{"rect": [0, 400, 100, 500], "replace": "X"}])
        assert res.report["changes"] == 0
        assert any("không có chữ" in w.lower() or "trống" in w.lower()
                   for w in res.report["warnings"]), res.report["warnings"]


class TestFastCmap:
    """File Illustrator/Photoshop 36MB: rawdict mất 15-22s, texttrace tức thì.

    _CharMap phải dùng đường nhanh mà vẫn đủ: đúng glyph, đúng font/size/màu,
    idempotent 0 pixel.
    """

    def test_fast_source_maps_style_and_geometry(self):
        doc, page = _doc_with(["Nguyễn Văn An", "Trần Thị Bình"])
        cm = _CharMap(page, fast=True)
        m = cm.matches("Văn An")
        assert len(m) == 1
        fr = cm.fragments(m[0])[0]
        assert fr["font"].startswith("DejaVu") and fr["size"] == 12.0
        assert fr["rect"].x0 == pytest.approx(
            fitz.Font(fontfile=FV).text_length("Nguyễn ", 12) + 70, abs=0.6)

    def test_fast_cmap_idempotent_zero_pixels(self):
        doc, page = _doc_with(["Nguyễn Văn An sinh ngày 15/3/1990"])
        b = io.BytesIO(); doc.subset_fonts(); doc.save(b, garbage=3, deflate=True)
        data = b.getvalue()
        res = edit_pdf_bytes(data, [{"find": "Nguyễn Văn An",
                                     "replace": "Nguyễn Văn An"}], fast=True)
        a = fitz.open(stream=data, filetype="pdf")[0].get_pixmap(dpi=150)
        c = fitz.open(stream=res.pdf, filetype="pdf")[0].get_pixmap(dpi=150)
        A, B = bytes(a.samples), bytes(c.samples)
        n = sum(1 for i in range(0, len(A), 3)
                if A[i] != B[i] or A[i+1] != B[i+1] or A[i+2] != B[i+2])
        assert n == 0, f"{n} pixel khác — đường fast làm lệch font/size/màu"

    def test_autodetect_slow_file_uses_fast(self):
        doc, page = _doc_with(["thử tự động"])
        b = io.BytesIO(); doc.subset_fonts(); doc.save(b, garbage=3, deflate=True)
        res = edit_pdf_bytes(b.getvalue(), [{"find": "thử", "replace": "test"}],
                             fast="auto")
        assert res.report["changes"] == 1


class TestFontGate:
    """Ca của sếp (PDF Illustrator font SVN-Gilroy, máy không có):
    engine phải TỪ CHỐI ghi chứ không được chèn Helvetica đại — thà không sửa
    còn hơn cho ra file 'dán chữ' lộ liễu."""

    def test_missing_font_blocks_write(self, tmp_path):
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((70, 100), "Bonjour", fontname="tiro", fontsize=14)
        b = io.BytesIO(); doc.save(b); data = b.getvalue()
        # ép resolve_font trượt: họ font lạ hoắc không có trên máy
        res = edit_pdf_bytes(data, [{"rect": [60, 88, 140, 106], "page": 1,
                                     "replace": "Xin chào",
                                     "font_file": "/khong/co.ttf"}])
        assert res.pdf is None or res.report["changes"] == 0
        assert "font" in " ".join(res.report["warnings"] + [
            res.report.get("error", "")]).lower()

    def test_rect_rule_shape_stays_in_rect(self):
        """Ô cắt giữa dòng: chỉ glyph >=50% trong ô bị sửa, phần còn lại nguyên."""
        doc, page = _doc_with(["Công ty TNHH Hà An", "dòng hai giữ nguyên"])
        f = fitz.Font(fontfile=FV)
        x_ha = 70 + f.text_length("Công ty TNHH ", 12)     # mép trái glyph 'H'
        b = io.BytesIO(); doc.subset_fonts(); doc.save(b, garbage=3, deflate=True)
        res = edit_pdf_bytes(b.getvalue(),
                             [{"rect": [72, 90, x_ha - 1, 104], "page": 1,
                               "replace": "XYZ"}])
        t = fitz.open(stream=res.pdf, filetype="pdf")[0].get_text(sort=True)
        assert "XYZ" in t
        assert "Hà An" in t, f"'Hà An' ngoài ô phải còn nguyên: {t!r}"
        assert "dòng hai giữ nguyên" in t
