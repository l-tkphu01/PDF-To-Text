"""Tích hợp OCRmyPDF + Tesseract. Chỉ thêm lớp chữ trong suốt, không đổi hình thức trang."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import fitz
import numpy as np
from PIL import Image, ImageDraw, ImageOps

log = logging.getLogger(__name__)

LANGS = {"vie": ["vie"], "eng": ["eng"], "vie+eng": ["vie", "eng"]}
MODES = {"auto", "fast", "balanced", "high"}
ENGINES = {"auto", "vietocr", "tesseract"}


class OcrUnavailable(Exception):
    """Thiếu Tesseract / ngôn ngữ / OCRmyPDF."""


@dataclass
class OcrOptions:
    lang: str = "vie+eng"
    mode: str = "balanced"  # fast | balanced | high (auto đã được quyết định trước)
    engine: str = "auto"  # auto | vietocr | tesseract
    preserve: bool = True
    tessdata_fast: str = ""
    tessdata_best: str = ""
    vietocr_weights_dir: str = ""
    jobs: int = 2
    max_pages: int = 0

    def langs(self) -> list[str]:
        if self.lang not in LANGS:
            raise ValueError(f"Ngôn ngữ OCR không hợp lệ: {self.lang}")
        return LANGS[self.lang]

    def tessdata(self, prefer_best: bool = False) -> tuple[str, list[str]]:
        """Trả về (thư mục tessdata, cảnh báo). high -> best; còn lại -> fast; có dự phòng."""
        warns: list[str] = []
        need = [f"{l}.traineddata" for l in self.langs()]

        def ok(d: str) -> bool:
            return bool(d) and all((Path(d) / n).exists() for n in need)

        if self.mode == "high" or prefer_best:
            if ok(self.tessdata_best):
                return self.tessdata_best, warns
            if self.mode == "high":
                warns.append("Không tìm thấy tessdata_best; dùng dữ liệu ngôn ngữ mặc định (kém chính xác hơn).")
        if ok(self.tessdata_fast):
            return self.tessdata_fast, warns
        if ok(self.tessdata_best):
            return self.tessdata_best, warns
        return os.environ.get("TESSDATA_PREFIX", ""), warns


def tesseract_exe() -> str | None:
    return shutil.which("tesseract")


def tesseract_info(tessdata: str = "") -> dict:
    exe = tesseract_exe()
    if not exe:
        return {"available": False, "version": None, "languages": []}
    try:
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
        first = (ver.stdout or ver.stderr).splitlines()[0] if (ver.stdout or ver.stderr) else ""
        cmd = [exe, "--list-langs"] + (["--tessdata-dir", tessdata] if tessdata else [])
        langs = subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.splitlines()[1:]
        return {"available": True, "version": first, "languages": [l.strip() for l in langs if l.strip()]}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "version": None, "languages": [], "error": str(e)}


def ensure_ready(opts: OcrOptions) -> tuple[str, list[str]]:
    if not tesseract_exe():
        raise OcrUnavailable("Không tìm thấy Tesseract OCR. Cài Tesseract hoặc dùng Docker.")
    tessdata, warns = opts.tessdata()
    info = tesseract_info(tessdata)
    missing = [l for l in opts.langs() if l not in info["languages"]]
    if missing:
        raise OcrUnavailable(f"Tesseract thiếu dữ liệu ngôn ngữ: {', '.join(missing)}.")
    return tessdata, warns


def _env_for(tessdata: str):
    if tessdata:
        os.environ["TESSDATA_PREFIX"] = tessdata


def page_spec(pages: list[int]) -> str:
    """Danh sách trang 0-based -> chuỗi OCRmyPDF 1-based, ví dụ '1,3-5'."""
    nums = sorted({p + 1 for p in pages})
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ",".join(out)


def _min_effective_dpi(src: Path, pages: list[int]) -> float | None:
    """DPI thực tế nhỏ nhất của ảnh trên các trang cần OCR (không tin metadata xres=96)."""
    dpis: list[float] = []
    try:
        with fitz.open(str(src)) as d:
            for pno in pages[:10]:
                if pno >= d.page_count:
                    continue
                for info in d[pno].get_image_info()[:3]:
                    r = fitz.Rect(info["bbox"])
                    w, h = info.get("width") or 0, info.get("height") or 0
                    if w and h and r.width > 10 and r.height > 10:
                        dpis.append(min(w * 72.0 / r.width, h * 72.0 / r.height))
    except Exception:  # noqa: BLE001
        return None
    return min(dpis) if dpis else None


def ocr_pdf_pages(src: Path, dst: Path, pages: list[int], opts: OcrOptions, force: bool = False) -> list[str]:
    """OCRmyPDF cho các trang chỉ định (0-based). force=True rasterize trang (dùng cho trang có lớp chữ lỗi)."""
    if not pages:
        shutil.copyfile(src, dst)
        return []
    import ocrmypdf

    tessdata, warns = ensure_ready(opts)
    _env_for(tessdata)
    min_dpi = _min_effective_dpi(src, pages)
    low_res = min_dpi is not None and min_dpi < 190
    kw: dict = dict(
        language=opts.langs(),
        output_type="pdf",
        pages=page_spec(pages),
        skip_text=not force,
        force_ocr=force,
        optimize=0,
        jobs=opts.jobs,
        progress_bar=False,
        tesseract_oem=1,
        invalidate_digital_signatures=True,
        tesseract_timeout=600.0,
    )
    if opts.preserve:
        kw.update(deskew=False, rotate_pages=False, clean=False, clean_final=False, remove_background=False)
        # Chỉ oversample khi ảnh scan thực sự có DPI thấp; không phóng to ảnh 1-bit >= 200 DPI (gây nhòe dấu)
        if opts.mode == "high" and low_res:
            kw["oversample"] = 300
    else:
        if opts.mode == "fast":
            kw.update(deskew=False, rotate_pages=False)
        else:
            kw.update(deskew=True, rotate_pages=True)
        if low_res:
            kw["oversample"] = {"fast": 0, "balanced": 300, "high": 350}[opts.mode]
    log.info("OCRmyPDF pages=%s force=%s mode=%s lang=%s min_dpi=%s", kw["pages"], force, opts.mode, opts.lang,
             round(min_dpi, 1) if min_dpi else None)
    try:
        ocrmypdf.ocr(str(src), str(dst), **kw)
    except ocrmypdf.exceptions.PriorOcrFoundError:
        shutil.copyfile(src, dst)
        warns.append("Một số trang đã có lớp chữ; giữ nguyên.")
    except ocrmypdf.exceptions.EncryptedPdfError as e:
        raise OcrUnavailable("PDF bị mã hóa; không thể OCR.") from e
    return warns


def _prep_region(png: Path, mode: str, preserve: bool):
    """Tiền xử lý chỉ phục vụ OCR (không ghi lại vào PDF)."""
    if mode != "high":
        return
    with Image.open(png) as im:
        g = ImageOps.autocontrast(im.convert("L"), cutoff=1)
        g.save(png, dpi=im.info.get("dpi", (300, 300)))


def _mask_existing_words(im: Image.Image, page: fitz.Page, clip: fitz.Rect, dpi: int) -> None:
    """Tô trắng các từ điện tử đã có sẵn trong vùng clip trước khi OCR để tránh tạo lớp chữ trùng lặp."""
    scale = dpi / 72.0
    draw = ImageDraw.Draw(im)
    for w in page.get_text("words"):
        wr = fitz.Rect(w[:4]) & clip
        if wr.is_empty:
            continue
        x0 = max(0, int((wr.x0 - clip.x0 - 2) * scale))
        y0 = max(0, int((wr.y0 - clip.y0 - 2) * scale))
        x1 = min(im.width, int((wr.x1 - clip.x0 + 2) * scale))
        y1 = min(im.height, int((wr.y1 - clip.y0 + 2) * scale))
        draw.rectangle([x0, y0, x1, y1], fill="white")


def ocr_regions(src: Path, dst: Path, regions: dict[int, list[list[float]]], opts: OcrOptions) -> tuple[list[str], int]:
    """OCR từng vùng ảnh trong trang đã có chữ, chèn lớp chữ trong suốt (PDF text-only của Tesseract).
    Tô trắng chữ điện tử có sẵn trước khi OCR để không tạo chữ trùng lặp. Trả về (cảnh báo, số vùng)."""
    shutil.copyfile(src, dst)
    warns: list[str] = []
    done = 0
    if not regions:
        return warns, 0
    exe = tesseract_exe()
    tessdata, w = ensure_ready(opts)
    warns += w
    dpi = {"fast": 200, "balanced": 200, "high": 300}[opts.mode]
    tmp = Path(tempfile.mkdtemp(prefix="region_", dir=str(Path(dst).parent)))
    doc = fitz.open(str(dst))
    try:
        for pno, rects in sorted(regions.items()):
            page = doc[pno]
            if page.rotation != 0:
                warns.append(f"Trang {pno + 1} bị xoay ({page.rotation}°): bỏ qua OCR vùng ảnh để tránh lệch lớp chữ.")
                continue
            for k, r in enumerate(rects):
                clip = fitz.Rect(r) & page.rect
                if clip.is_empty:
                    continue
                png = tmp / f"p{pno}_{k}.png"
                pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), clip=clip, alpha=False)
                im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                _mask_existing_words(im, page, clip, dpi)
                im.save(png, dpi=(dpi, dpi))
                _prep_region(png, opts.mode, opts.preserve)
                base = tmp / f"p{pno}_{k}_out"
                cmd = [exe, str(png), str(base), "-l", "+".join(opts.langs()), "--dpi", str(dpi),
                       "--oem", "1", "-c", "textonly_pdf=1"]
                if tessdata:
                    cmd += ["--tessdata-dir", tessdata]
                cmd.append("pdf")
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                out_pdf = Path(str(base) + ".pdf")
                if res.returncode != 0 or not out_pdf.exists():
                    warns.append(f"OCR vùng ảnh trang {pno + 1} thất bại: {res.stderr.strip()[:150]}")
                    continue
                with fitz.open(str(out_pdf)) as ov:
                    if ov.page_count and ov[0].get_text().strip():
                        page.show_pdf_page(clip, ov, 0)
                        done += 1
        if done:
            _save_pdf_safely(doc, dst, tmp)
        return warns, done
    finally:        
        try:
            doc.close()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)


def _find_missed_strips(page: fitz.Page, dpi: int = 150) -> list[tuple[fitz.Rect, bool]]:
    """Phát hiện các dải chữ (dòng biểu mẫu có dòng chấm, số trang 1 chữ số...) bị bộ phân tách bố cục PSM 3 bỏ sót."""
    scale = dpi / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, alpha=False)
    gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    # Ngưỡng thích ứng theo độ sáng nền giấy (xử lý được cả giấy scan ngả vàng/xám, tránh kích hoạt trên ảnh tối)
    bg = float(np.percentile(gray, 75))
    if bg < 110:
        return []
    thresh = min(180.0, bg - 45.0)
    ink = (gray < thresh).copy()
    existing_words = page.get_text("words")
    for w in existing_words:
        x0 = max(0, int((w[0] - 4) * scale))
        y0 = max(0, int((w[1] - 4) * scale))
        x1 = min(pix.width, int((w[2] + 4) * scale))
        y1 = min(pix.height, int((w[3] + 4) * scale))
        ink[y0:y1, x0:x1] = False
    mx, my = int(pix.width * 0.02), int(pix.height * 0.01)
    ink[:my, :] = False
    ink[-my:, :] = False
    ink[:, :mx] = False
    ink[:, -mx:] = False

    # Lọc bụi scan đơn lẻ 1-2px
    nb = (ink[:-2, :-2].astype(np.uint8) + ink[:-2, 1:-1] + ink[:-2, 2:]
          + ink[1:-1, :-2] + ink[1:-1, 2:]
          + ink[2:, :-2] + ink[2:, 1:-1] + ink[2:, 2:])
    clean = np.zeros_like(ink)
    clean[1:-1, 1:-1] = ink[1:-1, 1:-1] & (nb >= 2)

    row_counts = clean.sum(axis=1)
    top_cut, bot_cut = int(pix.height * 0.08), int(pix.height * 0.92)
    active = row_counts >= 4
    active[:top_cut] = row_counts[:top_cut] >= 2
    active[bot_cut:] = row_counts[bot_cut:] >= 2

    bands: list[tuple[fitz.Rect, bool]] = []
    i, n = 0, len(active)
    while i < n:
        if not active[i]:
            i += 1
            continue
        j = i
        while j < n:
            if active[j]:
                j += 1
            elif j + 2 < n and (active[j + 1] or active[j + 2]):
                j += 1
            else:
                break
        h_pt = (j - i) / scale
        if 6.0 <= h_pt <= 45.0:
            sub = clean[i:j, :]
            cols = np.where(sub.any(axis=0))[0]
            if len(cols) > 0:
                gaps = np.where(np.diff(cols) > int(50 * scale))[0]
                starts = np.concatenate([[0], gaps + 1])
                ends = np.concatenate([gaps, [len(cols) - 1]])
                for s, e in zip(starts, ends):
                    cx0, cx1 = int(cols[s]), int(cols[e]) + 1
                    w_pt = (cx1 - cx0) / scale
                    box_ink = int(sub[:, cx0:cx1].sum())
                    fill = box_ink / max(1, (j - i) * (cx1 - cx0))
                    y_frac = (i / scale) / max(page.rect.height, 1.0)
                    x_mid = ((cx0 + cx1) / 2.0) / max(pix.width, 1.0)
                    # Số trang có thể nằm giữa hoặc góc trái/phải ở lề trên/dưới (bỏ qua nếu lề đó đã có số trang rồi)
                    is_pnum = ((y_frac < 0.08 or y_frac > 0.92) and 0.05 <= x_mid <= 0.95
                               and 3.5 <= w_pt <= 35.0 and box_ink >= 15 and 0.1 <= fill <= 0.7)
                    if is_pnum:
                        near_y = i / scale
                        already = any(
                            w[4].strip().isdigit() and abs(w[1] - near_y) < 25.0
                            for w in existing_words
                        )
                        if already:
                            is_pnum = False
                    is_body = w_pt >= 25.0 and box_ink >= 60 and 0.03 <= fill <= 0.65
                    if is_body or is_pnum:
                        r = fitz.Rect(max(0, cx0 / scale - 5), max(0, i / scale - 5),
                                      min(page.rect.width, cx1 / scale + 5), min(page.rect.height, j / scale + 5))
                        bands.append((r, is_pnum))
        i = j + 1
    return bands


def supplement_missed_lines(src: Path, dst: Path, pages: list[int], opts: OcrOptions) -> int:
    """Bổ sung lớp chữ trong suốt cho các dòng đơn lẻ / số trang bị OCRmyPDF (PSM 3) bỏ sót.
    Chỉ chạy trên phần chưa có lớp chữ (không tạo trùng lặp, không đụng các dòng đã nhận diện tốt)."""
    shutil.copyfile(src, dst)
    if not pages or opts.mode == "fast":
        return 0
    exe = tesseract_exe()
    if not exe:
        return 0
    tessdata, _ = opts.tessdata(prefer_best=True)
    dpi = 300
    tmp = Path(tempfile.mkdtemp(prefix="supp_", dir=str(Path(dst).parent)))
    doc = fitz.open(str(dst))
    added = 0
    try:
        for pno in sorted(set(pages)):
            if pno >= doc.page_count:
                continue
            page = doc[pno]
            if page.rotation != 0:
                continue
            strips = _find_missed_strips(page)
            if not strips or len(strips) > 15:
                continue  # tránh can thiệp trang đồ họa dày đặc
            for k, (r, is_pnum) in enumerate(strips):
                pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), clip=r, alpha=False)
                im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                _mask_existing_words(im, page, r, dpi)
                pad = 24 if is_pnum else 12
                canvas = Image.new("RGB", (im.width + 2 * pad, im.height + 2 * pad), "white")
                canvas.paste(im, (pad, pad))
                png = tmp / f"p{pno}_{k}.png"
                canvas.save(png, dpi=(dpi, dpi))
                base = tmp / f"p{pno}_{k}_out"
                if is_pnum:
                    # Dùng --psm 10 (1 chữ số) hoặc --psm 8 (nhiều chữ số) xuất text rồi chèn chữ trong suốt
                    # (render_mode=3), tránh lỗi xuất PDF sinh số khoa học (1e+08) của Tesseract ở psm=10.
                    pnum_psm = "10" if r.width < 18 else "8"
                    cmd = [exe, str(png), "stdout", "-l", "+".join(opts.langs()), "--dpi", str(dpi),
                           "--oem", "1", "--psm", pnum_psm, "-c", "tessedit_char_whitelist=0123456789"]
                    if tessdata:
                        cmd += ["--tessdata-dir", tessdata]
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                    digits = re.sub(r"\D+", "", res.stdout or "")
                    if digits and len(digits) <= 4:
                        fs = max(8.0, min(14.0, (r.height - 6.0) * 0.85))
                        page.insert_text((r.x0 + 4.0, r.y1 - 5.0), digits, fontname="helv", fontsize=fs, render_mode=3)
                        added += 1
                    continue
                psm = "7" if r.height < 28 else "6"
                cmd = [exe, str(png), str(base), "-l", "+".join(opts.langs()), "--dpi", str(dpi),
                       "--oem", "1", "--psm", psm, "-c", "textonly_pdf=1"]
                if tessdata:
                    cmd += ["--tessdata-dir", tessdata]
                cmd.append("pdf")
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                out_pdf = Path(str(base) + ".pdf")
                if res.returncode != 0 or not out_pdf.exists():
                    continue
                with fitz.open(str(out_pdf)) as ov:
                    txt = ov[0].get_text().strip() if ov.page_count else ""
                    if not re.search(r"[\w]", txt):
                        continue
                    pad_pt = pad * 72.0 / dpi
                    target = fitz.Rect(r.x0 - pad_pt, r.y0 - pad_pt, r.x1 + pad_pt, r.y1 + pad_pt)
                    page.show_pdf_page(target, ov, 0)
                    added += 1
        if added:
            log.info("Đã bổ sung %s dòng/số trang bị bỏ sót", added)
            _save_pdf_safely(doc, dst, tmp)
        return added
    finally:
        try:
            doc.close()
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)


def _save_pdf_safely(doc: fitz.Document, dst: Path, tmp: Path) -> None:
    try:
        doc.saveIncr()
    except Exception:  # noqa: BLE001
        tmp_out = tmp / "full.pdf"
        doc.save(str(tmp_out), garbage=0, deflate=True)
        doc.close()
        shutil.copyfile(tmp_out, dst)
