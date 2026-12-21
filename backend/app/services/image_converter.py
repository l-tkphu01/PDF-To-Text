"""Chuyển JPG/JPEG/PNG sang PDF bằng img2pdf (không nén lại, không thay đổi pixel)."""
from __future__ import annotations

import io
import logging
from pathlib import Path

import fitz
import img2pdf
from PIL import Image, ImageOps

log = logging.getLogger(__name__)
Image.MAX_IMAGE_PIXELS = 400_000_000  # chặn decompression bomb nhưng vẫn cho phép ảnh scan khổ lớn

_UNKNOWN_DPI_THRESHOLD = 96  # img2pdf trả (96,96) khi ảnh không có DPI


def make_layout_fun(default_dpi: int):
    """Kích thước trang = pixel / DPI. Ảnh không có DPI hợp lệ dùng default_dpi.
    Giữ nguyên tỷ lệ khung hình, không cắt, không kéo giãn."""

    def layout(imgwidthpx, imgheightpx, ndpi):
        dx, dy = ndpi
        if not dx or not dy or dx <= _UNKNOWN_DPI_THRESHOLD or dy <= _UNKNOWN_DPI_THRESHOLD:
            dx = dy = default_dpi
        w = imgwidthpx * 72.0 / dx
        h = imgheightpx * 72.0 / dy
        return w, h, w, h

    return layout


def _lossless_png_bytes(path_or_img) -> bytes:
    """Phương án dự phòng không mất dữ liệu: bỏ kênh alpha (trên nền trắng) và lưu PNG."""
    im = path_or_img if isinstance(path_or_img, Image.Image) else Image.open(path_or_img)
    try:
        dpi = im.info.get("dpi")
        im.load()
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            im = bg
        elif im.mode in ("I;16", "I"):
            im = im.point(lambda v: v / 256).convert("L")
        elif im.mode not in ("1", "L", "RGB"):
            im = im.convert("RGB")
        buf = io.BytesIO()
        im.save(buf, format="PNG", dpi=dpi) if dpi else im.save(buf, format="PNG")
        return buf.getvalue()
    finally:
        pass


def _apply_exif_orientation_needed(path: Path) -> bool:
    try:
        with Image.open(path) as im:
            return (im.getexif().get(0x0112, 1) or 1) != 1
    except Exception:  # noqa: BLE001
        return False


def image_to_pdf(src: Path, dst: Path, default_dpi: int = 300) -> int:
    """Trả về số trang (luôn 1). img2pdf nhúng trực tiếp luồng JPEG/PNG gốc khi có thể."""
    layout = make_layout_fun(default_dpi)
    src = Path(src)
    try:
        data = img2pdf.convert(str(src), layout_fun=layout)
    except Exception as e:  # noqa: BLE001 (alpha, 16-bit, v.v.)
        log.info("img2pdf trực tiếp thất bại (%s); dùng PNG không mất dữ liệu", e)
        data = img2pdf.convert(_lossless_png_bytes(src), layout_fun=layout)
    # Ảnh JPEG có EXIF xoay: bù bằng /Rotate trên trang (không đổi điểm ảnh).
    if _apply_exif_orientation_needed(src):
        data = _apply_exif_rotation(src, data)
    Path(dst).write_bytes(data)
    return 1


def _apply_exif_rotation(src: Path, pdf_bytes: bytes) -> bytes:
    with Image.open(src) as im:
        orient = im.getexif().get(0x0112, 1)
    rot = {3: 180, 6: 90, 8: 270}.get(orient)
    if rot is None:
        return pdf_bytes
    doc = fitz.open("pdf", pdf_bytes)
    doc[0].set_rotation(rot)
    out = doc.tobytes(garbage=0, deflate=False)
    doc.close()
    return out


def merge_pdfs(sources: list[Path], dst: Path) -> int:
    """Gộp các PDF (mỗi trang giữ nguyên luồng ảnh) theo đúng thứ tự cho trước."""
    out = fitz.open()
    try:
        for s in sources:
            with fitz.open(str(s)) as d:
                out.insert_pdf(d)
        out.save(str(dst), garbage=0, deflate=False)
        return out.page_count
    finally:
        out.close()


def image_info(path: Path) -> dict:
    with Image.open(path) as im:
        dpi = im.info.get("dpi")
        return {"width": im.width, "height": im.height, "dpi": float(dpi[0]) if dpi else None, "mode": im.mode}
