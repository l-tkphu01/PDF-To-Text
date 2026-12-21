"""Tiện ích sinh dữ liệu kiểm thử thật (không dùng kết quả OCR giả)."""
from __future__ import annotations

import io
import os
import shutil
import sys
import zipfile
from pathlib import Path

import fitz
import pytest
from PIL import Image, ImageDraw, ImageFont

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

VI_TEXT = [
    "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM",
    "Độc lập - Tự do - Hạnh phúc",
    "Luật Giáo dục đại học quy định quyền và nghĩa vụ",
    "của sinh viên trong các cơ sở giáo dục",
]

FONT_CANDIDATES = [
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]


def find_font() -> str:
    for f in FONT_CANDIDATES:
        if Path(f).exists():
            return f
    pytest.skip("Không có font Unicode để sinh dữ liệu kiểm thử")


HAS_TESSERACT = bool(shutil.which("tesseract"))
HAS_SOFFICE = bool(shutil.which("soffice") or shutil.which("libreoffice"))


def tess_has_vie() -> bool:
    if not HAS_TESSERACT:
        return False
    from app.services.ocr_engine import tesseract_info

    return "vie" in tesseract_info()["languages"]


needs_ocr = pytest.mark.skipif(not tess_has_vie(), reason="Cần Tesseract + ngôn ngữ vie (chạy trong Docker)")
needs_soffice = pytest.mark.skipif(not HAS_SOFFICE, reason="Cần LibreOffice (chạy trong Docker)")


def text_image(lines=VI_TEXT, size=(1654, 700), font_size=44, dpi=200) -> Image.Image:
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(find_font(), font_size)
    y = 60
    for line in lines:
        d.text((80, y), line, fill="black", font=font)
        y += font_size + 30
    im.info["dpi"] = (dpi, dpi)
    return im


def make_text_pdf(path: Path, pages: int = 2) -> Path:
    doc = fitz.open()
    font = find_font()
    for i in range(pages):
        p = doc.new_page(width=595, height=842)
        p.insert_font(fontname="F0", fontfile=font)
        y = 80
        for line in VI_TEXT:
            p.insert_text((50, y), f"{line} (trang {i + 1})", fontname="F0", fontsize=14)
            y += 28
    doc.save(str(path))
    doc.close()
    return path


def make_scan_pdf(path: Path, pages: int = 1, dpi: int = 200) -> Path:
    doc = fitz.open()
    for _ in range(pages):
        buf = io.BytesIO()
        text_image(dpi=dpi).save(buf, "PNG")
        w, h = 1654 * 72 / dpi, 700 * 72 / dpi
        p = doc.new_page(width=w, height=h)
        p.insert_image(p.rect, stream=buf.getvalue())
    doc.save(str(path))
    doc.close()
    return path


def make_mixed_pdf(path: Path) -> Path:
    """Trang 1: văn bản số. Trang 2: ảnh scan. Trang 3: văn bản số + ảnh chứa chữ."""
    doc = fitz.open()
    font = find_font()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_font(fontname="F0", fontfile=font)
    for i, line in enumerate(VI_TEXT):
        p1.insert_text((50, 80 + 28 * i), line, fontname="F0", fontsize=14)
    buf = io.BytesIO()
    text_image().save(buf, "PNG")
    p2 = doc.new_page(width=595, height=842)
    p2.insert_image(fitz.Rect(0, 0, 595, 842 * 0.5), stream=buf.getvalue())
    p3 = doc.new_page(width=595, height=842)
    p3.insert_font(fontname="F0", fontfile=font)
    for i, line in enumerate(VI_TEXT * 2):
        p3.insert_text((50, 60 + 24 * i), line, fontname="F0", fontsize=12)
    p3.insert_image(fitz.Rect(30, 400, 565, 760), stream=buf.getvalue())
    doc.save(str(path))
    doc.close()
    return path


def make_docx(path: Path, fonts=("Times New Roman",), macros=False, pages=1) -> Path:
    rpr = "".join(f'<w:rFonts w:ascii="{f}" w:hAnsi="{f}"/>' for f in fonts)
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:rPr>{rpr}</w:rPr><w:t>Xin chào DocExtract – Bảo toàn nguyên bản</w:t></w:r></w:p></w:body></w:document>"
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
        z.writestr("docProps/app.xml", f'<?xml version="1.0" encoding="UTF-8"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Pages>{pages}</Pages></Properties>')
        if macros:
            z.writestr("word/vbaProject.bin", b"x")
    return path


@pytest.fixture
def tmp(tmp_path):
    return tmp_path


@pytest.fixture
def storage_env(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setenv("MAX_UPLOAD_MB", "20")
    monkeypatch.setenv("MAX_WORKERS", "2")
    return tmp_path / "storage"
