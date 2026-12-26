"""Hồi quy cho các lỗi tìm thấy khi review v6.2.3."""
import unicodedata

import pymupdf as fitz

import edit_text as et

FV = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _pdf(lines, rot=0, **kw):
    d = fitz.open()
    p = d.new_page()
    for pt, t in lines:
        p.insert_text(pt, t, fontname="dj", fontfile=FV, fontsize=12, **kw)
    d.subset_fonts()
    p = d[0]
    p.set_rotation(rot)
    return d.tobytes(garbage=3)


def _box(data, needle, n=0):
    p = fitz.open(stream=data, filetype="pdf")[0]
    return list(p.search_for(needle)[n] * p.rotation_matrix)


def _lines(data):
    return [x for x in fitz.open(stream=data, filetype="pdf")[0].get_text().split("\n") if x]


def test_box_edits_the_occurrence_it_covers():
    d = _pdf([((70, 100), "Gia: 100"), ((70, 200), "Gia: 100")])
    r = et.edit_pdf_bytes(d, [{"rect": _box(d, "100", 1), "replace": "001"}])
    assert _lines(r.pdf) == ["Gia: 100", "Gia: 001"]


def test_multiword_box_keeps_spaces():
    d = _pdf([((70, 100), "Ha An 123 Co")])
    r = et.edit_pdf_bytes(d, [{"rect": _box(d, "Ha An"), "replace": "An Ha"}])
    assert r.report["rules"][0]["hits"][0]["text_in_rect"] == "Ha An"
    assert _lines(r.pdf) == ["An Ha 123 Co"]


def test_two_line_box_writes_replacement_once():
    d = _pdf([((70, 100), "abc"), ((70, 114), "def")])
    box = _box(d, "abc")
    box[3] = _box(d, "def")[3]
    r = et.edit_pdf_bytes(d, [{"rect": box, "replace": "fed"}])
    assert _lines(r.pdf) == ["fed"]


def test_mixed_nfd_vietnamese_is_found():
    d = _pdf([((70, 100), "Vi\u00ea\u0323t Nam")])
    r = et.edit_pdf_bytes(d, [{"find": unicodedata.normalize("NFC", "Việt"),
                               "replace": "x"}], dry_run=True)
    assert r.report["total_hits"] == 1


def test_rect_on_rotated_page():
    d = _pdf([((70, 100), "Ngang 555")], rot=90)
    r = et.edit_pdf_bytes(d, [{"rect": _box(d, "555"), "replace": "955"}])
    assert _lines(r.pdf) == ["Ngang 955"]


def test_overlapping_boxes_are_vetoed():
    d = _pdf([((70, 100), "Total 12345")])
    box = _box(d, "12345")
    r = et.edit_pdf_bytes(d, [{"rect": box, "replace": "54321"},
                              {"rect": box, "replace": "11111"}])
    assert r.pdf is None and "cùng sửa" in r.report["error"]


def test_vertical_text_is_vetoed():
    d = _pdf([((100, 300), "Doc 123")], rotate=90)
    r = et.edit_pdf_bytes(d, [{"find": "123", "replace": "789", "font_file": FV}])
    assert r.pdf is None


def test_cid_hit_does_not_replace_other_hits_font():
    d = _pdf([((70, 100), "aaaa 111"), ((70, 200), "bbbb 222")])
    r = et.edit_pdf_bytes(d, [{"find": "111", "replace": "ZQ", "font_file": FV},
                              {"find": "222", "replace": "ab"}])
    spans = [s for b in fitz.open(stream=r.pdf)[0].get_text("dict")["blocks"]
             for l in b["lines"] for s in l["spans"]]
    assert all("Helvetica" not in s["font"] for s in spans)
