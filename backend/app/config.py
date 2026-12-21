"""Cấu hình ứng dụng (đọc từ biến môi trường, xem .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    storage_dir: Path
    max_upload_mb: int
    max_pages: int
    job_timeout_s: int
    soffice_timeout_s: int
    url_timeout_s: int
    max_redirects: int
    allow_private_urls: bool
    retention_hours: int
    default_dpi: int
    tessdata_fast: str
    tessdata_best: str
    vietocr_weights_dir: str
    max_workers: int
    ocr_jobs: int
    max_memory_mb: int
    soffice_path: str
    cors_origins: list[str]
    frontend_dist: str

    @property
    def originals_dir(self) -> Path:
        return self.storage_dir / "originals"

    @property
    def converted_dir(self) -> Path:
        return self.storage_dir / "converted"

    @property
    def temp_dir(self) -> Path:
        return self.storage_dir / "temp"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


def get_settings() -> Settings:
    root = Path(__file__).resolve().parents[2]
    storage = Path(os.environ.get("STORAGE_DIR", str(root / "storage"))).resolve()
    s = Settings(
        storage_dir=storage,
        max_upload_mb=_int("MAX_UPLOAD_MB", 200),
        max_pages=_int("MAX_PAGES", 2000),
        job_timeout_s=_int("JOB_TIMEOUT_SECONDS", 3600),
        soffice_timeout_s=_int("SOFFICE_TIMEOUT_SECONDS", 300),
        url_timeout_s=_int("URL_TIMEOUT_SECONDS", 60),
        max_redirects=_int("URL_MAX_REDIRECTS", 5),
        allow_private_urls=_bool("ALLOW_PRIVATE_URLS", False),
        retention_hours=_int("RETENTION_HOURS", 24),
        default_dpi=_int("DEFAULT_IMAGE_DPI", 300),
        tessdata_fast=os.environ.get("TESSDATA_FAST_DIR", ""),
        tessdata_best=os.environ.get("TESSDATA_BEST_DIR", ""),
        vietocr_weights_dir=os.environ.get("VIETOCR_WEIGHTS_DIR", ""),
        max_workers=max(1, _int("MAX_WORKERS", 2)),
        ocr_jobs=max(1, _int("OCR_JOBS", 2)),
        max_memory_mb=_int("MAX_MEMORY_MB", 0),
        soffice_path=os.environ.get("SOFFICE_PATH", ""),
        cors_origins=[o for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if o],
        frontend_dist=os.environ.get("FRONTEND_DIST", str(root / "frontend" / "dist")),
    )
    for d in (s.originals_dir, s.converted_dir, s.temp_dir):
        d.mkdir(parents=True, exist_ok=True)
    return s
