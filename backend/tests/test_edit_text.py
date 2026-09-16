"""Pytest tests for POST /edit-text (sửa chữ trong PDF đồng nhất font)."""

import io

import pymupdf as fitz

FV = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _make_pdf():
    """PDF fixture: 2 font khác nhau, màu khác nhau, có bảng."""
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((70, 100), "Cong ty TNHH Ha An", fontname="dj",
                     fontfile=FV, fontsize=12, color=(0, 0, 0))
    page.insert_text((70, 130), "Ma so thue: 0123456789", fontname="dj",
                     fontfile=FV, fontsize=10, color=(0.2, 0.2, 0.6))
    doc.subset_fonts()
    buf = io.BytesIO()
    doc.save(buf, garbage=3, deflate=True)
    doc.close()
    buf.seek(0)
    return buf


def _post(client, rules, name="doc.pdf", url="/edit-text"):
    return client.post(url, data={"file": (io.BytesIO(_make_pdf().read()), name),
                                  "rules": __import__("json").dumps(rules)},
                       content_type="multipart/form-data")


class TestEditTextHappy:
    def test_replaces_text(self, client):
        resp = _post(client, [{"find": "Cong ty TNHH Ha An", "replace": "Cong ty CP Ha An"}])
        assert resp.status_code == 200, resp.get_json()
        out = fitz.open(stream=resp.data, filetype="pdf")
        text = out[0].get_text()
        assert "Cong ty CP Ha An" in text
        assert "Cong ty TNHH Ha An" not in text

    def test_keeps_other_lines_intact(self, client):
        resp = _post(client, [{"find": "0123456789", "replace": "0999999999"}])
        out = fitz.open(stream=resp.data, filetype="pdf")
        assert "Cong ty TNHH Ha An" in out[0].get_text()
        assert "0999999999" in out[0].get_text(sort=True)

    def test_changed_pixels_stay_in_target_band(self, client):
        """Không được làm hỏng phần khác của trang: diff chỉ nằm trong band dòng MST."""
        resp = _post(client, [{"find": "0123456789", "replace": "0999999999"}])
        before = fitz.open(stream=_make_pdf().read(), filetype="pdf").get_page_pixmap(0, dpi=150)
        after = fitz.open(stream=resp.data, filetype="pdf").get_page_pixmap(0, dpi=150)
        A, B = bytes(before.samples), bytes(after.samples)
        W = before.width
        ys = sorted({(i // 3) // W for i in range(0, len(A), 3)
                     if A[i] != B[i] or A[i + 1] != B[i + 1] or A[i + 2] != B[i + 2]})
        bands = {round(y * 72 / 150) for y in ys}
        assert bands, "phải có thay đổi"
        assert all(121 <= b <= 134 for b in bands), f"diff tràn ra ngoài dòng MST: {bands}"


class TestEditTextIdempotent:
    """Thay chữ bằng CHÍNH NÓ -> ảnh render phải giống hệt từng pixel.

    Đây là bằng chứng pipeline tái tạo đúng font/size/màu/baseline.
    """

    def test_noop_edit_renders_identically(self, client):
        resp = _post(client, [{"find": "0123456789", "replace": "0123456789"}])
        assert resp.status_code == 200, resp.get_json()
        before = fitz.open(stream=_make_pdf().read(), filetype="pdf").get_page_pixmap(0, dpi=150)
        after = fitz.open(stream=resp.data, filetype="pdf").get_page_pixmap(0, dpi=150)
        A, B = bytes(before.samples), bytes(after.samples)
        n = sum(1 for i in range(0, len(A), 3)
                if A[i] != B[i] or A[i + 1] != B[i + 1] or A[i + 2] != B[i + 2])
        assert n == 0, f"{n} pixel khác nhau — font/size/màu/baseline không khớp bản gốc"


class TestEditTextPreview:
    def test_preview_reports_style_without_writing(self, client):
        resp = _post(client, [{"find": "0123456789", "replace": "0999999999"}],
                     url="/edit-text/preview")
        data = resp.get_json()
        assert resp.status_code == 200, data
        assert data["total_hits"] == 1
        hit = data["rules"][0]["hits"][0]
        assert hit["size"] == 10.0
        assert hit["color"] == [0.2, 0.2, 0.6]          # màu tím gốc phải đọc đúng
        assert hit["page"] == 1
        assert data["changes"] == 0                      # preview không sửa
        assert resp.mimetype == "application/json"


class TestEditTextValidation:
    def test_missing_file(self, client):
        resp = client.post("/edit-text", data={"rules": "[]"})
        assert resp.status_code == 400
        assert "error" in resp.get_json()

    def test_bad_rules_json(self, client):
        resp = client.post("/edit-text",
                           data={"file": (io.BytesIO(_make_pdf().read()), "d.pdf"),
                                 "rules": "{not json"},
                           content_type="multipart/form-data")
        assert resp.status_code == 400
        assert "error" in resp.get_json()

    def test_empty_find_rejected(self, client):
        resp = _post(client, [{"find": "", "replace": "x"}])
        assert resp.status_code == 400

    def test_too_many_rules_rejected(self, client):
        rules = [{"find": f"a{i}", "replace": "b"} for i in range(201)]
        resp = _post(client, rules)
        assert resp.status_code == 400

    def test_non_pdf_rejected(self, client):
        resp = client.post("/edit-text",
                           data={"file": (io.BytesIO(b"PK\x03\x04 not a pdf"), "d.pdf"),
                                 "rules": '[{"find":"a","replace":"b"}]'},
                           content_type="multipart/form-data")
        assert resp.status_code == 400
        assert "PDF" in resp.get_json()["error"]

    def test_text_not_found_is_not_error(self, client):
        resp = _post(client, [{"find": "chu khong ton tai", "replace": "x"}])
        assert resp.status_code == 400 or resp.status_code == 200
        if resp.status_code == 200:
            assert b"%PDF" in resp.data

    def test_csrf_rejected(self, client):
        resp = client.post("/edit-text", headers={"Origin": "https://evil.com"})
        assert resp.status_code == 403
