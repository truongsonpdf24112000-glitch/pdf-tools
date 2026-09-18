"""Test CID-reuse: in chữ mới bằng CHÍNH font subset nhúng trong PDF
(qua bảng ToUnicode đảo ngược + clone toán tử gốc trong content stream),
không cần file font trên máy. Là đường ưu tiên số 1."""

import io
import json

import pymupdf as fitz

import edit_text

FV = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _make_pdf():
    """PDF 1 trang, font DejaVu SUBSET — base font thật là 'DejaVu Sans Book'."""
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


def _post(client, rules, url="/edit-text"):
    return client.post(url, data={"file": (io.BytesIO(_make_pdf().read()), "doc.pdf"),
                                  "rules": json.dumps(rules)},
                       content_type="multipart/form-data")


class TestCidPreferred:
    def test_cid_path_used_when_font_available(self, client):
        """CID thắng cả khi máy CÓ font: preview phải báo cid_reuse cho font đó."""
        resp = _post(client, [{"find": "0123456789", "replace": "0987654321"}],
                     url="/edit-text/preview")
        assert resp.status_code == 200, resp.get_json()
        info = list(resp.get_json()["rules"][0]["fonts"].values())[0]
        assert info["cid_reuse"] is True

    def test_writes_with_embedded_font_only(self, client, monkeypatch):
        """Máy KHÔNG tìm thấy font nào (fc-match trả rỗng) — CID vẫn sửa được,
        vì dùng chính font nhúng. Đây là lý do CID là đường số 1."""
        monkeypatch.setattr(edit_text, "_fc_match", lambda spec: ("", "", ""))
        resp = _post(client, [{"find": "0123456789", "replace": "0987654321"}])
        assert resp.status_code == 200, resp.data[:200]
        out = fitz.open(stream=resp.data, filetype="pdf")
        assert "0987654321" in out[0].get_text(sort=True)
        assert "0123456789" not in out[0].get_text()

    def test_diff_stays_in_target_band(self, client, monkeypatch):
        monkeypatch.setattr(edit_text, "_fc_match", lambda spec: ("", "", ""))
        resp = _post(client, [{"find": "0123456789", "replace": "0987654321"}])
        assert resp.status_code == 200
        src = _make_pdf().read()
        before = fitz.open(stream=src, filetype="pdf").get_page_pixmap(0, dpi=150)
        after = fitz.open(stream=resp.data, filetype="pdf").get_page_pixmap(0, dpi=150)
        A, B = bytes(before.samples), bytes(after.samples)
        W = before.width
        ys = sorted({(i // 3) // W for i in range(0, len(A), 3) if A[i:i+3] != B[i:i+3]})
        bands = {round(y * 72 / 150) for y in ys}
        assert all(121 <= b <= 134 for b in bands), f"diff tràn band dòng MST: {bands}"

    def test_preview_reports_cid_without_font_file(self, client, monkeypatch):
        monkeypatch.setattr(edit_text, "_fc_match", lambda spec: ("", "", ""))
        # '123' có trong subset (dòng MST) -> đường CID dùng được
        resp = _post(client, [{"find": "Ha An", "replace": "Ha An 123"}],
                     url="/edit-text/preview")
        data = resp.get_json()
        assert data["total_hits"] >= 1
        info = list(data["rules"][0]["fonts"].values())[0]
        assert info["cid_reuse"] is True and info["ok"] is True


class TestCidVeto:
    def test_missing_char_falls_back_to_machine_font(self, client):
        """Font subset CHƯA TỪNG in 'Z'/'Q' -> CID không vẽ được; engine rơi về
        tìm font trên máy (DejaVu đủ glyph) -> vẫn sửa được, CID phải OFF."""
        resp = _post(client, [{"find": "Ha An", "replace": "Ha ZQ An"},
                              ], url="/edit-text/preview")
        info = list(resp.get_json()["rules"][0]["fonts"].values())[0]
        assert not info.get("cid_reuse")
        resp2 = _post(client, [{"find": "Ha An", "replace": "Ha ZQ An"}])
        assert resp2.status_code == 200, resp2.data[:300]
        assert "ZQ" in fitz.open(stream=resp2.data, filetype="pdf")[0].get_text(sort=True)

    def test_missing_char_and_no_font_vetoes_with_named_chars(self, client, monkeypatch):
        """Không có CID cho 'Z'/'Q' VÀ máy không có font thay -> veto nêu đích
        danh ký tự — đúng cam kết với sếp: báo thiếu gì, không làm file nửa vời."""
        monkeypatch.setattr(edit_text, "_fc_match", lambda spec: ("", "", ""))
        resp = _post(client, [{"find": "Ha An", "replace": "Ha ZQ An"}])
        assert resp.status_code == 422, resp.data[:300]
        err = resp.get_json()["error"]
        assert "Z" in err and "Q" in err, err

    def test_explicit_font_file_wins_over_cid(self, client):
        """Sếp chỉ định font file -> tôn trọng, không đi CID."""
        resp = _post(client, [{"find": "0123456789", "replace": "0987654321",
                               "font_file": FV}], url="/edit-text/preview")
        assert resp.status_code == 200, resp.get_json()
        info = list(resp.get_json()["rules"][0]["fonts"].values())[0]
        assert not info.get("cid_reuse")


class TestCidUnit:
    def test_font_cid_map_roundtrip(self):
        """font_cid_map đọc đúng subset: có '0', không có 'Z'."""
        doc = fitz.open(stream=_make_pdf().read(), filetype="pdf")
        cid = edit_text.cid_reuse.font_cid_map(doc, doc[0], "DejaVu Sans Book")
        assert cid and "0" in cid["u2c"] and "Z" not in cid["u2c"]

    def test_missing_chars(self):
        doc = fitz.open(stream=_make_pdf().read(), filetype="pdf")
        cid = edit_text.cid_reuse.font_cid_map(doc, doc[0], "DejaVu Sans Book")
        assert cid
        assert edit_text.cid_reuse.missing_chars(cid, "ZQ 100") == ["Q", "Z"]
        assert edit_text.cid_reuse.missing_chars(cid, "0987654321 ") == []
