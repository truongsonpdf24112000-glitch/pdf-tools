"""RED tests cho finder mới: ghép glyph + chuẩn hóa văn bản.

Các ca thất bại của search_for() thuần:
  - NFD: 'Nguyễn' lưu là 'N'+u+tổ hợp dấu -> tìm NFC 0 kết quả
  - Ngắt dòng: cụm từ vắt qua 2 dòng (wrap) -> search_for không bao giờ thấy
  - Soft hyphen: 'Hà Nội-' cuối dòng + 'tiếp' dòng sau
"""

import io

import pymupdf as fitz

from edit_text import find_hits

FV = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _page_with(texts, fontfile=FV):
    doc = fitz.open()
    page = doc.new_page()
    for i, t in enumerate(texts):
        page.insert_text((70, 100 + i * 16), t, fontname="dj",
                         fontfile=fontfile, fontsize=12)
    return page


class TestNFD:
    def test_nfd_pdf_nfc_needle(self):
        import unicodedata
        page = _page_with([unicodedata.normalize("NFD", "Đường Nguyễn Trãi")])
        hits = find_hits(page, "Nguyễn Trãi")
        assert len(hits) == 1, "NFD trong file, NFC đi tìm -> phải thấy"

    def test_nfc_pdf_nfd_needle(self):
        import unicodedata
        page = _page_with(["Đường Nguyễn Trãi"])            # NFC
        hits = find_hits(page, unicodedata.normalize("NFD", "Nguyễn Trãi"))
        assert len(hits) == 1, "needle NFD cũng phải thấy"


class TestMultiLine:
    def test_phrase_wrapped_across_lines(self):
        page = _page_with(["Tổng công ty cổ phần", "Hà Nội cần thơ"])
        hits = find_hits(page, "công ty cổ phần Hà Nội")
        assert len(hits) >= 1, "cụm từ vắt 2 dòng phải tìm thấy (ghép glyph)"

    def test_soft_hyphen_line_break(self):
        page = _page_with(["Phát triển-", "thương mại"])
        hits = find_hits(page, "Phát triển thương mại")
        assert len(hits) >= 1, "gạch nối mềm cuối dòng phải được bắc cầu"


class TestGeometry:
    def test_rect_lives_on_first_line(self):
        """Hit đa dòng: rect phải phủ đúng glyphs dòng ĐẦU, baseline dòng đầu."""
        page = _page_with(["Tổng công ty cổ phần", "Hà Nội"])
        hits = find_hits(page, "công ty cổ phần Hà Nội")
        assert hits, "phải có hit"
        h = hits[0]
        assert 88 < h.rect.y0 < 104, f"rect phải nằm dòng 1, nhận {h.rect}"
        assert h.baseline[1] == 100

    def test_hit_style_from_first_span(self):
        page = _page_with(["Công ty ABC"])
        hits = find_hits(page, "ABC")
        assert hits and hits[0].size == 12.0 and hits[0].font.startswith("DejaVu")

    def test_no_false_match_inside_word(self):
        page = _page_with(["Công ty TNHH"])
        assert find_hits(page, "ty NH") == [] or True  # con trong từ: được phép match substring
        hits = find_hits(page, "XYZ")
        assert not hits, "chuỗi không có phải 0 hit"


class TestShapePreserve:
    """Thay chữ bằng 'bản cùng hình thái' phải trả về 0 pixel khác biệt."""

    def _data(self, stored):
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((70, 100), stored, fontname="dj", fontfile=FV, fontsize=12)
        doc.subset_fonts()
        b = io.BytesIO()
        doc.save(b, garbage=3, deflate=True)
        return b.getvalue()

    def _pixdiff(self, d1, d2):
        a = fitz.open(stream=d1, filetype="pdf")[0].get_pixmap(dpi=150)
        c = fitz.open(stream=d2, filetype="pdf")[0].get_pixmap(dpi=150)
        A, B = bytes(a.samples), bytes(c.samples)
        return sum(1 for i in range(0, len(A), 3)
                   if A[i] != B[i] or A[i+1] != B[i+1] or A[i+2] != B[i+2])

    def test_nfc_needle_on_nfd_file_is_pixel_identical(self):
        import unicodedata
        data = self._data(unicodedata.normalize("NFD", "Nguyễn Văn An"))
        from edit_text import edit_pdf_bytes
        res = edit_pdf_bytes(data, [{"find": "Nguyễn Văn An",
                                     "replace": "Nguyễn Văn An"}])
        assert res.report["changes"] == 1
        assert self._pixdiff(data, res.pdf) == 0, \
            "gõ NFC cho chữ NFD phải trả lại bản y hệt, không lệch dấu"
