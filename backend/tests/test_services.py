import io
import zipfile

import fitz
import pytest
from PIL import Image

from app.services import file_manager as fm
from app.services import image_converter, tiff_converter, url_fetcher, word_converter
from app.services.document_detector import UnsupportedFormat, detect
from app.services.pdf_analyzer import ProtectedDocument, analyze_pdf, garbled_ratio

from .conftest import make_docx, make_mixed_pdf, make_scan_pdf, make_text_pdf, text_image


# ---------- Document Detector ----------
def test_detect_pdf_and_mismatch(tmp_path):
    p = make_text_pdf(tmp_path / "a.pdf")
    d = detect(p, "a.pdf")
    assert d.kind == "pdf" and not d.extension_mismatch
    renamed = tmp_path / "x.png"
    renamed.write_bytes(p.read_bytes())
    d = detect(renamed, "x.png")
    assert d.kind == "pdf" and d.extension_mismatch and d.warnings


def test_detect_images_and_tiff(tmp_path):
    im = text_image()
    im.save(tmp_path / "a.png")
    im.save(tmp_path / "a.jpg")
    im.save(tmp_path / "a.tif")
    assert detect(tmp_path / "a.png").format == "PNG"
    assert detect(tmp_path / "a.jpg").format == "JPEG"
    assert detect(tmp_path / "a.tif").kind == "tiff"


def test_detect_docx_macro_and_invalid(tmp_path):
    ok = make_docx(tmp_path / "a.docx")
    assert detect(ok).kind == "docx"
    m = make_docx(tmp_path / "m.docx", macros=True)
    assert detect(m).has_macros
    zp = tmp_path / "z.docx"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("hello.txt", "x")
    with pytest.raises(UnsupportedFormat):
        detect(zp)
    bad = tmp_path / "b.pdf"
    bad.write_bytes(b"this is not a pdf")
    with pytest.raises(UnsupportedFormat):
        detect(bad)
    ext = tmp_path / "a.exe"
    ext.write_bytes(b"MZ")
    with pytest.raises(UnsupportedFormat):
        detect(ext)


def test_detect_and_normalize_backslash_zip_docx(tmp_path):
    """File .docx ký số Windows có thể lưu tên mục trong ZIP bằng dấu '\\' (word\\document.xml)."""
    bs = tmp_path / "signed.docx"
    with zipfile.ZipFile(bs, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word\\document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>')
        z.writestr("word\\fontTable.xml", '<w:fonts xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:font w:name="Times New Roman"/></w:fonts>')
        z.writestr("_xmlsignatures\\sig1.xml", "<sig/>")
    det = detect(bs)
    assert det.kind == "docx" and det.has_digital_signature
    assert "times new roman" in word_converter.docx_declared_fonts(bs)
    norm = tmp_path / "norm.docx"
    word_converter._normalize_docx_zip_slashes(bs, norm)
    with zipfile.ZipFile(norm) as z:
        assert "word/document.xml" in z.namelist()
        assert all("\\" not in n for n in z.namelist())


# ---------- PDF Analyzer ----------
def test_analyze_text_scan_mixed(tmp_path):
    a = analyze_pdf(make_text_pdf(tmp_path / "t.pdf"))
    assert a.doc_type == "text" and not a.needs_ocr and a.text_layer_status == "full"
    s = analyze_pdf(make_scan_pdf(tmp_path / "s.pdf", pages=2))
    assert s.doc_type == "scan" and s.needs_ocr and s.pages_of("scan") == [0, 1]
    m = analyze_pdf(make_mixed_pdf(tmp_path / "m.pdf"))
    assert [p.page_type for p in m.pages] == ["text", "scan", "mixed"]
    assert m.doc_type == "mixed" and m.pages[2].ocr_regions


def test_analyze_scan_page_with_corner_signature_stamp(tmp_path):
    """Trang scan toàn trang có đóng 1 khối text chữ ký số nhỏ ở góc (>25 từ nhưng <18% diện tích) vẫn phải OCR."""
    src = tmp_path / "stamp_scan.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    buf = io.BytesIO()
    Image.new("RGB", (800, 1100), "white").save(buf, format="PNG")
    page.insert_image(fitz.Rect(0, 0, 595, 842), stream=buf.getvalue())
    page.insert_textbox(
        fitz.Rect(380, 20, 560, 90),
        "99 30 11 Nguoi ky: CUC THONG TIN VA TRUYEN THONG CHINH PHU Email: test@chinhphu.vn Co quan: VAN PHONG CHINH PHU Thoi gian ky: 03.12.2026 14:18:12 +07:00",
        fontsize=7,
    )
    doc.save(str(src))
    doc.close()

    a = analyze_pdf(src)
    assert a.needs_ocr is True
    assert len(a.pages[0].ocr_regions) == 1


def test_analyze_protected(tmp_path):
    src = make_text_pdf(tmp_path / "t.pdf")
    doc = fitz.open(str(src))
    out = tmp_path / "enc.pdf"
    doc.save(str(out), encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    with pytest.raises(ProtectedDocument):
        analyze_pdf(out)


def test_garbled_ratio():
    assert garbled_ratio("Văn bản bình thường") == 0
    assert garbled_ratio("\ufffd\ufffd\ufffdabc") > 0.1
    assert garbled_ratio("\ue001\ue002\ue003x") > 0.1


# ---------- Image / TIFF ----------
def test_image_to_pdf_keeps_pixels_and_ratio(tmp_path):
    src = tmp_path / "a.jpg"
    text_image(dpi=200).save(src, dpi=(200, 200), quality=95)
    out = tmp_path / "a.pdf"
    assert image_converter.image_to_pdf(src, out) == 1
    doc = fitz.open(str(out))
    page = doc[0]
    assert abs(page.rect.width - 1654 * 72 / 200) < 0.5
    assert abs(page.rect.height - 700 * 72 / 200) < 0.5
    # JPEG được nhúng nguyên luồng (không nén lại)
    img = doc.extract_image(page.get_images()[0][0])
    assert img["ext"] == "jpeg" and img["width"] == 1654
    assert img["image"] == src.read_bytes()


def test_image_without_dpi_uses_default(tmp_path):
    src = tmp_path / "n.png"
    Image.new("RGB", (900, 600), "white").save(src)
    out = tmp_path / "n.pdf"
    image_converter.image_to_pdf(src, out, default_dpi=300)
    with fitz.open(str(out)) as d:
        assert abs(d[0].rect.width - 900 * 72 / 300) < 0.5


def test_png_with_alpha(tmp_path):
    src = tmp_path / "alpha.png"
    Image.new("RGBA", (400, 300), (255, 0, 0, 128)).save(src)
    out = tmp_path / "alpha.pdf"
    image_converter.image_to_pdf(src, out)
    with fitz.open(str(out)) as d:
        assert d.page_count == 1


def test_merge_keeps_user_order(tmp_path):
    paths = []
    for i, (w, h) in enumerate([(400, 300), (300, 500), (600, 200)]):
        p = tmp_path / f"{i}.png"
        Image.new("RGB", (w, h), "white").save(p, dpi=(300, 300))
        out = tmp_path / f"{i}.pdf"
        image_converter.image_to_pdf(p, out)
        paths.append(out)
    merged = tmp_path / "m.pdf"
    order = [paths[2], paths[0], paths[1]]
    assert image_converter.merge_pdfs(order, merged) == 3
    with fitz.open(str(merged)) as d:
        assert [round(d[i].rect.width) for i in range(3)] == [round(600 * 72 / 300), round(400 * 72 / 300), round(300 * 72 / 300)]


def test_multipage_tiff(tmp_path):
    frames = [text_image(lines=[f"Trang {i + 1}"], size=(800 + 100 * i, 500)) for i in range(4)]
    src = tmp_path / "m.tiff"
    frames[0].save(src, save_all=True, append_images=frames[1:], dpi=(200, 200))
    out = tmp_path / "m.pdf"
    assert tiff_converter.tiff_to_pdf(src, out) == 4
    with fitz.open(str(out)) as d:
        assert d.page_count == 4
        assert [round(d[i].rect.width) for i in range(4)] == [round((800 + 100 * i) * 72 / 200) for i in range(4)]


def test_single_page_tiff(tmp_path):
    src = tmp_path / "s.tif"
    text_image().save(src, dpi=(300, 300))
    out = tmp_path / "s.pdf"
    assert tiff_converter.tiff_to_pdf(src, out) == 1


# ---------- File manager ----------
def test_sanitize_and_traversal(tmp_path):
    assert fm.sanitize_filename("../../etc/passwd") == "passwd"
    assert fm.sanitize_filename("C:\\Windows\\hợp đồng.pdf") == "hợp đồng.pdf"
    assert "\x00" not in fm.sanitize_filename("a\x00b.pdf")
    with pytest.raises(fm.InvalidId):
        fm.safe_join(tmp_path, "..", "x")
    with pytest.raises(fm.InvalidId):
        fm.check_id("../../x")
    assert fm.check_id("a" * 32)


def test_stream_limit(tmp_path):
    with pytest.raises(fm.FileTooLarge):
        fm.stream_to_file(io.BytesIO(b"x" * 2048), tmp_path / "f", 1024)
    assert not (tmp_path / "f").exists()
    n, sha = fm.stream_to_file(io.BytesIO(b"abc"), tmp_path / "g", 1024)
    assert n == 3 and sha == fm.sha256_file(tmp_path / "g")


# ---------- SSRF ----------
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/a.pdf", "http://localhost/a.pdf", "http://10.0.0.5/a.pdf",
    "http://169.254.169.254/latest/meta-data", "http://192.168.1.1/x.pdf", "http://[::1]/x.pdf",
    "file:///etc/passwd", "ftp://example.com/a.pdf", "http://user:pw@example.com/a.pdf",
    "http://0.0.0.0/a.pdf", "http://2130706433/a.pdf",
])
def test_ssrf_blocked(url):
    with pytest.raises(url_fetcher.UnsafeUrl):
        url_fetcher.validate_url(url)


def test_ssrf_redirect_revalidated(monkeypatch, tmp_path):
    monkeypatch.setattr(url_fetcher.socket, "getaddrinfo",
                        lambda h, p, **k: [(2, 1, 6, "", ("93.184.216.34" if "good" in h else "127.0.0.1", p))])

    class Resp:
        status = 302

        def getheader(self, n, d=None):
            return "http://evil.internal/secret.pdf" if n == "Location" else d

    class Conn:
        def request(self, *a, **k): pass
        def getresponse(self): return Resp()
        def close(self): pass

    monkeypatch.setattr(url_fetcher._Conn, "make", staticmethod(lambda *a, **k: Conn()))
    with pytest.raises(url_fetcher.UnsafeUrl):
        url_fetcher.fetch_url("http://good.example/a.pdf", tmp_path / "o", 1000)


# ---------- Word helpers ----------
def test_docx_font_detection(tmp_path):
    p = make_docx(tmp_path / "f.docx", fonts=("Times New Roman", "Be Vietnam Pro"), pages=3)
    fonts = word_converter.docx_declared_fonts(p)
    assert {"times new roman", "be vietnam pro"} <= fonts
    assert word_converter.docx_expected_pages(p) == 3
