import fitz
import pytest

from app.services import ocr_engine, pdf_converter, quality_validator
from app.services.ocr_engine import OcrOptions, page_spec
from app.services.pdf_analyzer import analyze_pdf

from .conftest import make_mixed_pdf, make_scan_pdf, make_text_pdf, needs_ocr, text_image


def test_page_spec():
    assert page_spec([0, 1, 2, 4, 6, 7]) == "1-3,5,7-8"
    assert page_spec([3]) == "4"


def test_lang_validation():
    with pytest.raises(ValueError):
        OcrOptions(lang="fra").langs()
    assert OcrOptions(lang="vie+eng").langs() == ["vie", "eng"]


def test_tessdata_prefers_best_in_high(tmp_path):
    fast, best = tmp_path / "fast", tmp_path / "best"
    for d in (fast, best):
        d.mkdir()
        (d / "vie.traineddata").write_bytes(b"x")
        (d / "eng.traineddata").write_bytes(b"x")
    o = OcrOptions(mode="high", tessdata_fast=str(fast), tessdata_best=str(best))
    assert o.tessdata()[0] == str(best)
    o.mode = "fast"
    assert o.tessdata()[0] == str(fast)
    o2 = OcrOptions(mode="high", tessdata_fast=str(fast), tessdata_best=str(tmp_path / "none"))
    path, warns = o2.tessdata()
    assert warns  # cảnh báo khi thiếu tessdata_best


def test_text_pdf_is_kept_byte_identical(tmp_path):
    src = make_text_pdf(tmp_path / "t.pdf")
    dst = tmp_path / "out.pdf"
    r = pdf_converter.make_searchable(src, dst, OcrOptions(), tmp_path / "w")
    assert not r.ocr_applied and not r.modified
    assert dst.read_bytes() == src.read_bytes()


def test_resolve_mode(tmp_path):
    assert pdf_converter.resolve_mode("fast") == "fast"
    assert pdf_converter.resolve_mode("auto") == "balanced"
    assert pdf_converter.resolve_mode("auto", image_hint={"width": 800, "height": 600, "dpi": None}) == "high"
    assert pdf_converter.resolve_mode("auto", image_hint={"width": 3000, "height": 2000, "dpi": 300}) == "balanced"
    p200 = make_scan_pdf(tmp_path / "s200.pdf", dpi=200)
    assert pdf_converter.resolve_mode("auto", analyze_pdf(p200), p200) == "balanced"
    p100 = make_scan_pdf(tmp_path / "s100.pdf", dpi=100)
    assert pdf_converter.resolve_mode("auto", analyze_pdf(p100), p100) == "high"


def test_validator_text_pdf_ok(tmp_path):
    src = make_text_pdf(tmp_path / "t.pdf")
    rep = quality_validator.validate(src, reference=src, with_confidence=False)
    st = {c.name: c.status for c in rep.checks}
    assert st["Mở PDF"] == "ok" and st["Số trang"] == "ok" and st["Kích thước/hướng trang"] == "ok"
    assert st["Tìm kiếm nội dung"] == "ok" and st["So sánh hình ảnh trước/sau"] == "ok"
    assert st["Unicode tiếng Việt"] == "ok"
    assert not rep.failed


def test_validator_detects_page_loss_and_blank_scan(tmp_path):
    ref = make_scan_pdf(tmp_path / "s.pdf", pages=2)
    one = tmp_path / "one.pdf"
    d = fitz.open(str(ref))
    d.select([0])
    d.save(str(one))
    rep = quality_validator.validate(one, reference=ref, with_confidence=False)
    assert rep.failed
    assert any(c.name == "Số trang" and c.status == "fail" for c in rep.checks)
    # PDF scan chưa OCR: có hình nhưng không có chữ -> cảnh báo trang có thể bị bỏ sót
    rep2 = quality_validator.validate(ref, reference=ref, with_confidence=False)
    assert any(c.name == "Trang có thể bị bỏ sót" and c.status == "warn" for c in rep2.checks)


def test_validator_detects_visual_change_and_unreadable(tmp_path):
    a = make_scan_pdf(tmp_path / "a.pdf")
    b = tmp_path / "b.pdf"
    doc = fitz.open()
    p = doc.new_page(width=fitz.open(str(a))[0].rect.width, height=fitz.open(str(a))[0].rect.height)
    p.draw_rect(p.rect, color=(0, 0, 0), fill=(0, 0, 0))
    doc.save(str(b))
    rep = quality_validator.validate(b, reference=a, with_confidence=False)
    assert any(c.name == "So sánh hình ảnh trước/sau" and c.status == "warn" for c in rep.checks)
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4 garbage")
    assert quality_validator.validate(bad).failed


# ---------- Cần Tesseract thật ----------
@needs_ocr
def test_ocr_scan_pdf_end_to_end(tmp_path):
    src = make_scan_pdf(tmp_path / "s.pdf", pages=2)
    dst = tmp_path / "o.pdf"
    r = pdf_converter.make_searchable(src, dst, OcrOptions(mode="balanced", engine="tesseract"), tmp_path / "w")
    assert r.ocr_applied and r.ocr_pages == [0, 1]
    with fitz.open(str(dst)) as d:
        assert d.page_count == 2
        text = d[0].get_text()
        assert "Độc lập" in text or "Hạnh phúc" in text
        assert d[0].search_for("Hạnh phúc")
    rep = quality_validator.validate(dst, reference=src, ocr_pages=r.ocr_pages, lang="vie+eng")
    st = {c.name: c.status for c in rep.checks}
    assert st["So sánh hình ảnh trước/sau"] == "ok"  # lớp chữ trong suốt không đổi hình thức
    assert st["Trùng lặp lớp văn bản"] == "ok"


@needs_ocr
def test_ocr_mixed_pdf_keeps_good_text_and_ocrs_image_region(tmp_path):
    src = make_mixed_pdf(tmp_path / "m.pdf")
    original_p1 = fitz.open(str(src))[0].get_text()
    dst = tmp_path / "o.pdf"
    r = pdf_converter.make_searchable(src, dst, OcrOptions(mode="balanced", engine="tesseract"), tmp_path / "w")
    assert r.ocr_pages == [1, 2]
    with fitz.open(str(dst)) as d:
        assert d[0].get_text() == original_p1  # trang chữ tốt giữ nguyên
        assert "Hạnh phúc" in d[1].get_text()
        t3 = d[2].get_text()
        assert t3.count("Hạnh phúc") >= 3  # chữ số có sẵn (2) + chữ OCR từ ảnh (>=1)
    rep = quality_validator.validate(dst, reference=src, ocr_pages=[], with_confidence=False)
    assert not rep.failed


@needs_ocr
def test_high_accuracy_marks_confidence(tmp_path):
    src = make_scan_pdf(tmp_path / "s.pdf", dpi=100)  # chất lượng thấp
    dst = tmp_path / "o.pdf"
    r = pdf_converter.make_searchable(src, dst, OcrOptions(mode="high", engine="tesseract"), tmp_path / "w")
    conf = quality_validator.ocr_confidence(dst, [0], "vie+eng", OcrOptions(mode="high").tessdata()[0])
    assert 1 in conf and "mean" in conf[1]


def test_vietocr_reading_order_and_engine_selection():
    from app.services.vietocr_engine import (
        _has_repetition_loop,
        _mask_dot_leaders,
        _sort_reading_order,
        _split_wide_crop,
        _tight_vertical_crop,
        _trim_repetition_tail,
    )
    import numpy as np

    # 1 cột: giữ đúng thứ tự trên -> dưới
    single = [(100.0, 400.0, 450.0, 420.0), (100.0, 50.0, 450.0, 70.0), (100.0, 200.0, 450.0, 220.0)]
    ordered = _sort_reading_order(single, 600.0)
    assert [r[1] for r in ordered] == [50.0, 200.0, 400.0]

    # Khối 2 cột rõ ràng (>= 4 hàng): đọc hết cột trái trước rồi sang cột phải
    two_col = [
        (40.0, 100.0, 250.0, 115.0), (350.0, 100.0, 550.0, 115.0),
        (40.0, 130.0, 250.0, 145.0), (350.0, 130.0, 550.0, 145.0),
        (40.0, 160.0, 250.0, 175.0), (350.0, 160.0, 550.0, 175.0),
        (40.0, 190.0, 250.0, 205.0), (350.0, 190.0, 550.0, 205.0),
    ]
    ord2 = _sort_reading_order(two_col, 600.0)
    assert [r[0] for r in ord2[:4]] == [40.0, 40.0, 40.0, 40.0]
    assert [r[0] for r in ord2[4:]] == [350.0, 350.0, 350.0, 350.0]

    # Khối 2 cột lệch trục có hộp cột phải bắc cầu giữa 2 dòng cột trái (như Nơi nhận / TM. CHÍNH PHỦ): vẫn tách gọn 2 cột
    asym_2col = [
        (100.0, 100.0, 200.0, 120.0), (410.0, 102.0, 520.0, 122.0),
        (100.0, 122.0, 355.0, 144.0), (420.0, 134.0, 520.0, 156.0),
        (100.0, 146.0, 350.0, 168.0), (415.0, 162.0, 525.0, 184.0),
        (100.0, 170.0, 310.0, 192.0),
        (100.0, 194.0, 280.0, 216.0), (415.0, 195.0, 515.0, 217.0),
    ]
    ord_asym = _sort_reading_order(asym_2col, 600.0)
    assert [r[0] for r in ord_asym[:5]] == [100.0] * 5
    assert all(r[0] >= 410.0 for r in ord_asym[5:])

    # Bảng nhiều cột (6 cột) không có ô băng qua giữa trang: PHẢI giữ thứ tự từng hàng trái -> phải, KHÔNG cắt đôi!
    table_6col = []
    xs = [(20.0, 80.0), (90.0, 160.0), (170.0, 260.0), (330.0, 400.0), (410.0, 490.0), (500.0, 580.0)]
    for row_i in range(5):
        y0 = 100.0 + row_i * 30.0
        for x0, x1 in xs:
            table_6col.append((x0, y0, x1, y0 + 16.0))
    ord_tbl = _sort_reading_order(table_6col, 600.0)
    # Hàng đầu tiên phải chứa đủ cả 6 cột từ x=20 đến x=500, không bị đẩy cột 4-6 xuống cuối
    assert [r[0] for r in ord_tbl[:6]] == [20.0, 90.0, 170.0, 330.0, 410.0, 500.0]

    # Cắt dòng dài theo khe trắng giữa các từ (không cắt xuyên chữ)
    line_img = np.full((28, 900, 3), 255, dtype=np.uint8)
    for k in range(10):
        bx = 15 + k * 86
        line_img[4:24, bx : bx + 72] = 0  # 10 khối từ, giữa mỗi từ có khe trắng 14px
    parts = _split_wide_crop(line_img, max_ratio=12.0)
    assert len(parts) >= 3
    assert all(p.shape[1] <= 380 for p in parts)

    # Cắt sát lề dọc theo mực chữ thật: không dính đường kẻ bảng ngang và cắt gọn dòng kề tràn vào hộp (kể cả khi thung lũng còn vài px nét dấu)
    page_img = np.full((140, 300, 3), 255, dtype=np.uint8)
    page_img[25:27, 10:290] = 0  # đường kẻ ngang của bảng
    page_img[34:46, 40:200] = 0  # dòng chữ phía trên tràn sâu vào mép hộp DBNet
    page_img[46:52, 80:84] = 0   # vài px chân chữ/dấu rải rác trong thung lũng liên dòng (không về hẳn 0)
    page_img[52:74, 40:220] = 0  # thân chữ chính (22px)
    tight = _tight_vertical_crop(page_img, 40, 38, 220, 78)
    assert 24 <= tight.shape[0] <= 34  # cắt gọn tại đáy thung lũng, bỏ sạch dòng chữ phía trên và đường kẻ

    # Xóa dải dấu chấm điền biểu mẫu kéo dài nhưng giữ nguyên khối chữ cao
    form_line = np.full((26, 260, 3), 255, dtype=np.uint8)
    form_line[4:22, 10:55] = 0  # nhãn chữ thật ("Số:")
    for dx in range(70, 240, 6):
        form_line[20:23, dx : dx + 3] = 0  # dải dấu chấm dài ~170px ở đáy dòng
    cleaned = _mask_dot_leaders(form_line)
    assert (cleaned[4:22, 10:55] < 100).any()  # giữ nguyên phần chữ
    assert not (cleaned[:, 80:230] < 100).any()  # đã xóa sạch dải dấu chấm

    # Phát hiện & cắt đuôi vòng lặp từ và lặp ký tự ảo tổng quát
    assert _has_repetition_loop("ĐẾN LIỆN THỊ THỊ THỊ THỊ THỊ THỊ")
    assert _has_repetition_loop("ngày năm 19 ngày năm 19 ngày năm 19")
    assert _has_repetition_loop("ngày... tháng.... năm........ingangengengengengengeeeeeeee")
    assert not _has_repetition_loop("Nghị định này quy định chi tiết một số điều của Luật Giáo dục")
    assert not _has_repetition_loop("Kinh phí hỗ trợ 10000000 đồng")
    assert _trim_repetition_tail("ĐẾN THỊ THỊ THỊ THỊ THỊ") == "ĐẾN"
    assert _trim_repetition_tail("ngày tháng năm.....ingangengengengengengeeeeeeee") == "ngày tháng năm"

    # Chọn engine tesseract tường minh
    assert pdf_converter.resolve_engine(OcrOptions(engine="tesseract"))[0] == "tesseract"


def test_vietocr_scan_pdf_end_to_end(tmp_path):
    from app.services.vietocr_engine import vietocr_info
    import os

    wdir = os.environ.get("VIETOCR_WEIGHTS_DIR", "")
    info = vietocr_info(wdir)
    if not info["available"] or not info["models"]:
        pytest.skip("Cần RapidOCR + VietOCR kèm trọng số cục bộ (chạy trong Docker)")
    src = make_scan_pdf(tmp_path / "s.pdf", pages=1)
    dst = tmp_path / "o.pdf"
    r = pdf_converter.make_searchable(
        src, dst, OcrOptions(mode="high", engine="vietocr", vietocr_weights_dir=wdir), tmp_path / "w"
    )
    assert r.ocr_applied and "VietOCR" in r.engine_used and r.confidence and 1 in r.confidence
    with fitz.open(str(dst)) as d:
        assert d.page_count == 1
        assert "Hạnh phúc" in d[0].get_text() and "Độc lập" in d[0].get_text()
        assert d[0].search_for("Hạnh phúc")
    rep = quality_validator.validate(
        dst, reference=src, ocr_pages=r.ocr_pages, lang="vie+eng", precomputed_confidence=r.confidence
    )
    st = {c.name: c.status for c in rep.checks}
    assert st["So sánh hình ảnh trước/sau"] == "ok"
    assert st["Unicode tiếng Việt"] == "ok"
    assert not rep.failed
