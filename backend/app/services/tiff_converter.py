"""Chuyển TIFF một/nhiều trang sang PDF, đọc đủ mọi trang và kiểm tra không thiếu trang."""
from __future__ import annotations

import logging
from pathlib import Path

import fitz
import img2pdf
from PIL import Image, ImageSequence

from .image_converter import _lossless_png_bytes, make_layout_fun

log = logging.getLogger(__name__)


class TiffError(Exception):
    pass


def count_frames(path: Path) -> int:
    with Image.open(path) as im:
        return getattr(im, "n_frames", 1)


def tiff_to_pdf(src: Path, dst: Path, default_dpi: int = 300) -> int:
    expected = count_frames(src)
    layout = make_layout_fun(default_dpi)
    pages = 0
    try:
        data = img2pdf.convert(str(src), layout_fun=layout)
        with fitz.open("pdf", data) as d:
            pages = d.page_count
        if pages != expected:
            raise TiffError(f"img2pdf trả về {pages}/{expected} trang")
        Path(dst).write_bytes(data)
        return pages
    except Exception as e:  # noqa: BLE001
        log.info("Chuyển TIFF trực tiếp không đạt (%s); dùng từng khung hình PNG không mất dữ liệu", e)

    frames: list[bytes] = []
    with Image.open(src) as im:
        for frame in ImageSequence.Iterator(im):
            frame.load()
            frames.append(_lossless_png_bytes(frame.copy()))
    if len(frames) != expected:
        raise TiffError(f"Chỉ đọc được {len(frames)}/{expected} trang TIFF.")
    data = img2pdf.convert(frames, layout_fun=layout)
    Path(dst).write_bytes(data)
    with fitz.open(str(dst)) as d:
        if d.page_count != expected:
            raise TiffError(f"PDF thiếu trang: {d.page_count}/{expected}.")
        return d.page_count
