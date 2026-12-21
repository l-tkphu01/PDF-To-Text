"""Chuyển PDF (đã có chữ / scan / hỗn hợp) thành Searchable PDF với việc giữ nguyên tối đa bản gốc."""
from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import fitz

from . import ocr_engine, vietocr_engine
from .ocr_engine import OcrOptions
from .pdf_analyzer import PdfAnalysis, analyze_pdf

log = logging.getLogger(__name__)
Progress = Callable[[str, str], None]


@dataclass
class ConvertResult:
    output: Path
    method: str
    ocr_applied: bool
    ocr_pages: list[int] = field(default_factory=list)  # 0-based
    warnings: list[str] = field(default_factory=list)
    modified: bool = False
    analysis: PdfAnalysis | None = None
    engine_used: str = "none"
    confidence: dict[int, dict] | None = None


def resolve_mode(mode: str, analysis: PdfAnalysis | None = None, src: Path | None = None, image_hint: dict | None = None) -> str:
    """Auto Detect: mặc định cân bằng; tài liệu độ phân giải thấp -> chính xác cao."""
    if mode != "auto":
        return mode
    if image_hint:
        dpi = image_hint.get("dpi")
        small = max(image_hint.get("width", 0), image_hint.get("height", 0)) < 1600
        if small or (dpi and dpi < 200):
            return "high"
        return "balanced"
    if analysis and src:
        try:
            with fitz.open(str(src)) as d:
                lows = []
                for p in analysis.pages:
                    if p.page_type in ("scan", "garbled"):
                        for info in d[p.index].get_image_info()[:3]:
                            r = fitz.Rect(info["bbox"])
                            w_px, h_px = info.get("width") or 0, info.get("height") or 0
                            if w_px and h_px and r.width > 10 and r.height > 10:
                                lows.append(min(w_px * 72.0 / r.width, h_px * 72.0 / r.height))
                            elif info.get("xres"):
                                lows.append(info["xres"])
                if lows and min(lows) < 180:
                    return "high"
        except Exception:  # noqa: BLE001
            pass
    return "balanced"


def resolve_engine(opts: OcrOptions) -> tuple[str, list[str]]:
    """Chọn engine OCR: auto ưu tiên VietOCR (RapidOCR DBNet + VietOCR) cho tiếng Việt ở chế độ balanced/high."""
    warns: list[str] = []
    avail = vietocr_engine.vietocr_info(opts.vietocr_weights_dir)["available"]
    if opts.engine == "tesseract":
        return "tesseract", warns
    if opts.engine == "vietocr":
        if avail:
            return "vietocr", warns
        warns.append("Máy chủ chưa cài VietOCR; tự động chuyển về OCRmyPDF + Tesseract.")
        return "tesseract", warns
    # auto: tiếng Việt + chế độ balanced/high -> VietOCR (độ chính xác dấu và bố cục vượt trội)
    if "vie" in opts.lang and opts.mode in ("balanced", "high") and avail:
        return "vietocr", warns
    return "tesseract", warns


def make_searchable(
    src: Path,
    dst: Path,
    opts: OcrOptions,
    workdir: Path,
    progress: Progress | None = None,
    analysis: PdfAnalysis | None = None,
) -> ConvertResult:
    progress = progress or (lambda s, m: None)
    src, dst, workdir = Path(src), Path(dst), Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    progress("analyzing", "Đang phân tích từng trang PDF")
    analysis = analysis or analyze_pdf(src)
    warnings: list[str] = []
    if analysis.page_count > 0 and not analysis.needs_ocr:
        shutil.copyfile(src, dst)
        blank = analysis.pages_of("blank")
        if blank:
            warnings.append(f"Trang trống (không chữ, không ảnh): {[p + 1 for p in blank][:30]}.")
        return ConvertResult(dst, "Giữ nguyên PDF – đã hỗ trợ sao chép văn bản, không OCR lại", False, [], warnings, False, analysis, "none")

    opts.mode = resolve_mode(opts.mode, analysis, src)
    engine, ew = resolve_engine(opts)
    warnings += ew

    scan = analysis.pages_of("scan")
    garbled = analysis.pages_of("garbled")
    regions = {p.index: p.ocr_regions for p in analysis.pages if p.page_type == "mixed" and p.ocr_regions}
    if garbled:
        warnings.append(
            f"Lớp chữ lỗi/không ánh xạ được Unicode ở trang {[p + 1 for p in garbled][:30]}: "
            "các trang này được OCR lại (trang được rasterize để giữ hình thức)."
        )

    cur = src
    step = 0
    confidence: dict[int, dict] | None = None
    engine_label = "Tesseract"

    if engine == "vietocr":
        model_name = "vgg_transformer" if opts.mode == "high" else "vgg_seq2seq"
        # Trang có lớp chữ lỗi font cần rasterize xóa lớp cũ trước; trang scan & mixed xử lý trực tiếp bằng VietOCR
        if garbled:
            progress("ocr", f"Đang thay thế lớp chữ lỗi ở {len(garbled)} trang")
            out = workdir / f"step{step}.pdf"
            warnings += ocr_engine.ocr_pdf_pages(cur, out, garbled, opts, force=True)
            cur, step = out, step + 1
        viet_pages = sorted(set(scan) | set(regions.keys()))
        if viet_pages:
            out = workdir / f"step{step}.pdf"
            vres = vietocr_engine.ocr_pdf_vietocr(
                cur,
                out,
                viet_pages,
                model_name=model_name,
                weights_dir=opts.vietocr_weights_dir,
                jobs=opts.jobs,
                skip_existing_words=True,
                progress=progress,
            )
            warnings += vres.warnings
            confidence = vres.confidence
            engine_label = f"PaddleOCR + VietOCR ({vres.model_used})"
            cur, step = out, step + 1
    else:
        progress("ocr", f"Đang nhận dạng OCR (Tesseract, {opts.mode}, {opts.lang})")
        if scan:
            out = workdir / f"step{step}.pdf"
            warnings += ocr_engine.ocr_pdf_pages(cur, out, scan, opts)
            cur, step = out, step + 1
        if garbled:
            out = workdir / f"step{step}.pdf"
            warnings += ocr_engine.ocr_pdf_pages(cur, out, garbled, opts, force=True)
            cur, step = out, step + 1
        if (scan or garbled) and opts.mode != "fast":
            out = workdir / f"step{step}.pdf"
            ocr_engine.supplement_missed_lines(cur, out, scan + garbled, opts)
            cur, step = out, step + 1
        if regions:
            progress("ocr", "Đang OCR các vùng hình ảnh có chữ trong trang đã có văn bản")
            out = workdir / f"step{step}.pdf"
            w, _ = ocr_engine.ocr_regions(cur, out, regions, opts)
            warnings += w
            cur, step = out, step + 1

    shutil.copyfile(cur, dst)
    ocr_pages = sorted(set(scan) | set(garbled) | set(regions))
    if analysis.has_digital_signature:
        warnings.append("PDF gốc có chữ ký số: bản chuyển đổi đã bị thay đổi nên chữ ký số không còn hiệu lực xác thực.")
    if engine == "vietocr":
        method = (
            f"PDF scan: {engine_label} bổ sung lớp chữ trong suốt"
            if analysis.doc_type == "scan"
            else f"PDF hỗn hợp: giữ lớp chữ tốt, {engine_label} OCR phần ảnh còn thiếu"
        )
    else:
        method = {
            "scan": "PDF scan: OCRmyPDF + Tesseract bổ sung lớp chữ trong suốt",
        }.get(analysis.doc_type, "PDF hỗn hợp: giữ lớp chữ tốt, OCR phần còn thiếu")
    return ConvertResult(dst, method, True, ocr_pages, warnings, True, analysis, engine_label, confidence)
