"""Điều phối chuyển đổi một mục (một tài liệu hoặc một nhóm ảnh gộp) -> Searchable PDF."""
from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Callable

import fitz

from . import image_converter, quality_validator, tiff_converter, word_converter
from .file_manager import sha256_file
from .ocr_engine import OcrOptions, OcrUnavailable, ensure_ready, tesseract_info
from .pdf_analyzer import analyze_pdf
from .pdf_converter import make_searchable, resolve_mode

log = logging.getLogger(__name__)
Emit = Callable[[str, str], None]


class ConversionFailed(Exception):
    pass


def _to_base_pdf(inp: dict, out: Path, work: Path, cfg: dict, emit: Emit) -> tuple[list[str], str]:
    """Đưa một đầu vào bất kỳ về PDF gốc (chưa OCR). Trả về (cảnh báo, kind)."""
    kind, path = inp["kind"], Path(inp["path"])
    if kind == "pdf":
        shutil.copyfile(path, out)
        return [], kind
    if kind == "image":
        emit("converting", f"Đang chuyển ảnh sang PDF: {inp.get('filename', '')}")
        image_converter.image_to_pdf(path, out, cfg["default_dpi"])
        return [], kind
    if kind == "tiff":
        emit("converting", f"Đang chuyển TIFF sang PDF: {inp.get('filename', '')}")
        tiff_converter.tiff_to_pdf(path, out, cfg["default_dpi"])
        return [], kind
    if kind in ("docx", "doc"):
        emit("converting", "Đang chuyển Word sang PDF bằng LibreOffice")
        ext = ".docx" if kind == "docx" else ".doc"
        w = word_converter.convert_word_to_pdf(path, ext, out, work / "lo", cfg["soffice_path"], cfg["soffice_timeout"])
        return w, kind
    raise ConversionFailed(f"Loại tệp không hỗ trợ: {kind}")


def process_item(spec: dict, emit: Emit) -> dict:
    cfg = spec["settings"]
    o = spec["options"]
    work = Path(spec["workdir"])
    work.mkdir(parents=True, exist_ok=True)
    output = Path(spec["output"])
    inputs = spec["inputs"]
    warnings: list[str] = []
    try:
        base = work / "base.pdf"
        if len(inputs) == 1:
            w, kind = _to_base_pdf(inputs[0], base, work, cfg, emit)
            warnings += w
        else:
            kind = "merged"
            parts = []
            for i, inp in enumerate(inputs):
                p = work / f"part{i}.pdf"
                w, _ = _to_base_pdf(inp, p, work, cfg, emit)
                warnings += w
                parts.append(p)
            emit("converting", f"Đang gộp {len(parts)} tệp thành một PDF theo thứ tự đã chọn")
            image_converter.merge_pdfs(parts, base)

        with fitz.open(str(base)) as d:
            base_pages = d.page_count
        if base_pages > cfg["max_pages"]:
            raise ConversionFailed(f"Tài liệu có {base_pages} trang, vượt giới hạn {cfg['max_pages']} trang.")

        opts = OcrOptions(
            lang=o["lang"], mode=o["mode"], engine=o.get("engine", "auto"), preserve=o["preserve"],
            tessdata_fast=cfg["tessdata_fast"], tessdata_best=cfg["tessdata_best"],
            vietocr_weights_dir=cfg.get("vietocr_weights_dir", ""), jobs=cfg["ocr_jobs"],
        )
        if opts.mode == "auto" and kind in ("image", "tiff"):
            try:
                opts.mode = resolve_mode("auto", image_hint=image_converter.image_info(Path(inputs[0]["path"])))
            except Exception:  # noqa: BLE001
                opts.mode = "balanced"
        emit("analyzing", "Đang phân tích lớp văn bản")
        analysis = analyze_pdf(base)

        # Chữ ký số: cảnh báo trước khi xử lý làm thay đổi tài liệu
        signed = spec.get("signed") or analysis.has_digital_signature
        modifies = analysis.needs_ocr or kind in ("docx", "doc")
        if signed and modifies and not spec.get("acknowledge_signature"):
            raise ConversionFailed(
                "Tài liệu có chữ ký số; chuyển đổi sẽ làm mất hiệu lực xác thực chữ ký. "
                "Hãy xác nhận cảnh báo rồi chuyển đổi lại."
            )
        if analysis.needs_ocr:
            from .pdf_converter import resolve_engine
            chosen_eng, _ = resolve_engine(opts)
            if chosen_eng == "tesseract" or analysis.pages_of("garbled"):
                try:
                    ensure_ready(OcrOptions(lang=opts.lang, mode="balanced", tessdata_fast=opts.tessdata_fast,
                                            tessdata_best=opts.tessdata_best))
                except OcrUnavailable as e:
                    raise ConversionFailed(str(e)) from e

        res = make_searchable(base, output, opts, work / "ocr", emit, analysis)
        warnings += res.warnings
        if kind in ("docx", "doc"):
            method = "Word → PDF bằng LibreOffice" + (" + OCR vùng ảnh có chữ" if res.ocr_applied else "; văn bản đã sao chép được, không OCR lại")
        elif kind in ("image", "tiff", "merged"):
            method = {"image": "Ảnh → PDF (img2pdf, không nén lại)", "tiff": "TIFF → PDF (img2pdf)",
                      "merged": "Gộp ảnh → PDF (img2pdf)"}[kind] + " + OCR"
        else:
            method = res.method

        # Kiểm tra chất lượng
        report = None
        status = "completed"
        if o.get("validate", True):
            emit("validating", "Đang kiểm tra chất lượng PDF đầu ra")
            reference = base if kind in ("pdf", "image", "tiff", "merged") else None
            tessdata = ""
            if res.ocr_applied:
                try:
                    tessdata, _ = opts.tessdata()
                except Exception:  # noqa: BLE001
                    tessdata = ""
            rep = quality_validator.validate(
                output, expected_pages=base_pages, reference=reference,
                ocr_pages=res.ocr_pages if res.ocr_applied else [], lang=opts.lang, tessdata=tessdata,
                with_confidence=(o["mode"] != "fast" and res.ocr_applied), jobs=opts.jobs,
                precomputed_confidence=res.confidence,
            )
            report = rep.to_dict()
            if rep.failed:
                status = "failed"
            elif rep.needs_review or warnings:
                status = "needs_review"
        elif warnings:
            status = "needs_review"

        # Toàn vẹn tệp gốc
        integrity = []
        for inp in inputs:
            now = sha256_file(Path(inp["path"]))
            integrity.append({"filename": inp.get("filename"), "sha256": now, "unchanged": now == inp.get("sha256")})

        preview_pdf = None
        if kind in ("image", "tiff", "merged") and spec.get("preview_output"):
            shutil.copyfile(base, spec["preview_output"])
            preview_pdf = spec["preview_output"]
        return {
            "status": status,
            "method": method,
            "mode_used": opts.mode,
            "engine_used": res.engine_used,
            "ocr_applied": res.ocr_applied,
            "ocr_pages": [p + 1 for p in res.ocr_pages],
            "pages": base_pages,
            "doc_type": analysis.doc_type,
            "warnings": warnings,
            "report": report,
            "integrity": integrity,
            "preview_pdf": preview_pdf,
            "output": str(output),
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)  # xóa tệp tạm sau khi hoàn thành
