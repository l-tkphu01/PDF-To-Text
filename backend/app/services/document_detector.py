"""Nhận diện định dạng tài liệu dựa trên nội dung thực tế (magic bytes), không tin phần mở rộng."""
from __future__ import annotations

import mmap
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED_EXTENSIONS = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".doc": "doc",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".tif": "tiff",
    ".tiff": "tiff",
}

FORMAT_LABELS = {"pdf": "PDF", "docx": "DOCX", "doc": "DOC", "jpeg": "JPEG", "png": "PNG", "tiff": "TIFF"}
CANONICAL_EXT = {"pdf": ".pdf", "docx": ".docx", "doc": ".doc", "jpeg": ".jpg", "png": ".png", "tiff": ".tif"}
MAX_UNCOMPRESSED_DOCX = 1024 * 1024 * 1024  # 1 GiB, chống zip bomb


class UnsupportedFormat(Exception):
    """Tệp không thuộc định dạng được hỗ trợ hoặc nội dung không khớp."""


@dataclass
class Detection:
    kind: str  # pdf | docx | doc | image | tiff
    format: str  # PDF | DOCX | DOC | JPEG | PNG | TIFF
    ext: str  # phần mở rộng chuẩn theo nội dung thực
    extension_mismatch: bool = False
    has_macros: bool = False
    has_digital_signature: bool = False
    warnings: list[str] = field(default_factory=list)


def _sniff(path: Path) -> str:
    with open(path, "rb") as f:
        head = f.read(2048)
    if not head:
        raise UnsupportedFormat("Tệp rỗng.")
    if b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole"
    raise UnsupportedFormat("Không nhận diện được định dạng thực tế của tệp (không phải PDF, Word, JPG, PNG hoặc TIFF).")


def _inspect_docx(path: Path) -> tuple[bool, bool]:
    try:
        with zipfile.ZipFile(path) as z:
            # Một số phần mềm ký số trên Windows đóng gói đường dẫn trong ZIP bằng dấu '\' thay vì '/'
            names = {n.replace("\\", "/") for n in z.namelist()}
            total = sum(i.file_size for i in z.infolist())
            if total > MAX_UNCOMPRESSED_DOCX:
                raise UnsupportedFormat("Tệp DOCX có dung lượng giải nén quá lớn (nghi ngờ zip bomb).")
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise UnsupportedFormat("Tệp ZIP này không phải tài liệu Word (.docx).")
            macros = any(n.lower().endswith("vbaproject.bin") for n in names)
            signed = any(n.startswith("_xmlsignatures/") for n in names)
            return macros, signed
    except zipfile.BadZipFile as e:
        raise UnsupportedFormat("Tệp DOCX bị hỏng hoặc không hợp lệ.") from e


def _is_word_ole(path: Path) -> bool:
    marker = "WordDocument".encode("utf-16-le")
    with open(path, "rb") as f:
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            return mm.find(marker) != -1


def detect(path: Path, filename: str | None = None) -> Detection:
    path = Path(path)
    declared = Path(filename or path.name).suffix.lower()
    if declared not in ALLOWED_EXTENSIONS:
        raise UnsupportedFormat(
            f"Phần mở rộng '{declared or '(không có)'}' không được hỗ trợ. "
            "Hỗ trợ: PDF, DOC, DOCX, JPG, JPEG, PNG, TIF, TIFF."
        )
    sniffed = _sniff(path)
    macros = signed = False
    warnings: list[str] = []
    if sniffed == "zip":
        macros, signed = _inspect_docx(path)
        fmt, kind = "docx", "docx"
    elif sniffed == "ole":
        if not _is_word_ole(path):
            raise UnsupportedFormat("Tệp OLE này không phải tài liệu Word (.doc).")
        fmt, kind = "doc", "doc"
    elif sniffed == "pdf":
        fmt = kind = "pdf"
    elif sniffed in ("jpeg", "png"):
        fmt, kind = sniffed, "image"
    else:
        fmt, kind = "tiff", "tiff"

    expected_kind = ALLOWED_EXTENSIONS[declared]
    mismatch = expected_kind != kind
    if mismatch:
        warnings.append(
            f"Phần mở rộng '{declared}' không khớp nội dung thực tế ({FORMAT_LABELS[fmt]}). "
            "Hệ thống xử lý theo định dạng thực tế."
        )
    if macros:
        warnings.append("Tài liệu chứa macro. Macro sẽ KHÔNG được thực thi khi chuyển đổi.")
    if signed:
        warnings.append("Tài liệu có chữ ký số. Chuyển đổi sẽ làm mất hiệu lực xác thực chữ ký.")
    return Detection(
        kind=kind,
        format=FORMAT_LABELS[fmt],
        ext=CANONICAL_EXT[fmt],
        extension_mismatch=mismatch,
        has_macros=macros,
        has_digital_signature=signed,
        warnings=warnings,
    )
