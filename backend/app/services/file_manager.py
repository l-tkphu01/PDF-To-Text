"""Lưu trữ tệp an toàn: chống path traversal, giới hạn dung lượng, SHA-256, dọn dẹp."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import unicodedata
import uuid
from pathlib import Path
from typing import BinaryIO

ID_RE = re.compile(r"^[0-9a-f]{32}$")
CHUNK = 1024 * 1024


class FileTooLarge(Exception):
    pass


class InvalidId(Exception):
    pass


def new_id() -> str:
    return uuid.uuid4().hex


def check_id(value: str) -> str:
    if not isinstance(value, str) or not ID_RE.match(value):
        raise InvalidId("Mã không hợp lệ.")
    return value


def sanitize_filename(name: str, default: str = "document") -> str:
    """Chỉ giữ tên tệp (bỏ đường dẫn), loại ký tự điều khiển / ký tự cấm; giữ dấu tiếng Việt."""
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = unicodedata.normalize("NFC", name)
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", name).strip(" .")
    name = name[:150]
    return name or default


def safe_join(base: Path, *parts: str) -> Path:
    base = Path(base).resolve()
    p = base.joinpath(*parts).resolve()
    if base != p and base not in p.parents:
        raise InvalidId("Đường dẫn không hợp lệ.")
    return p


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def stream_to_file(src: BinaryIO, dst: Path, max_bytes: int) -> tuple[int, str]:
    """Ghi luồng vào tệp, giới hạn dung lượng. Trả về (số byte, sha256)."""
    h = hashlib.sha256()
    total = 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as out:
        while True:
            chunk = src.read(CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                out.close()
                dst.unlink(missing_ok=True)
                raise FileTooLarge(f"Tệp vượt quá giới hạn {max_bytes // (1024 * 1024)} MB.")
            h.update(chunk)
            out.write(chunk)
    return total, h.hexdigest()


def doc_dir(originals: Path, doc_id: str) -> Path:
    return safe_join(originals, check_id(doc_id))


def write_meta(d: Path, meta: dict) -> None:
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf8")


def read_meta(d: Path) -> dict | None:
    p = d / "meta.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf8"))
    except Exception:  # noqa: BLE001
        return None


def cleanup_old(root: Path, max_age_hours: int) -> int:
    """Xóa thư mục con cũ hơn max_age_hours (bỏ qua tệp ẩn như .gitkeep). Trả về số mục đã xóa."""
    if max_age_hours <= 0 or not root.exists():
        return 0
    cutoff = time.time() - max_age_hours * 3600
    n = 0
    for child in root.iterdir():
        if child.name.startswith("."):
            continue
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink(missing_ok=True)
                n += 1
        except OSError:
            continue
    return n
