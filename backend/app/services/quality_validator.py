"""Quality Validator: kiểm tra PDF đầu ra. Độ tin cậy OCR KHÔNG phải bằng chứng đúng tuyệt đối."""
from __future__ import annotations

import logging
import re
import subprocess
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import fitz
import numpy as np

from .ocr_engine import tesseract_exe

log = logging.getLogger(__name__)

VI_DIACRITICS = set(
    "àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ"
    "ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ"
)
LOW_CONF = 60.0
RENDER_DPI = 100
MAX_VISUAL_PAGES = 50


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail | info | skip
    detail: str


@dataclass
class ValidationReport:
    checks: list[Check] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)
    low_confidence: dict[int, dict] = field(default_factory=dict)  # trang(1-based) -> {mean, boxes}
    page_count: int = 0

    def add(self, name: str, status: str, detail: str):
        self.checks.append(Check(name, status, detail))

    @property
    def needs_review(self) -> bool:
        return any(c.status in ("warn", "fail") for c in self.checks)

    @property
    def failed(self) -> bool:
        return any(c.status == "fail" for c in self.checks)

    def to_dict(self) -> dict:
        return {
            "needs_review": self.needs_review,
            "failed": self.failed,
            "page_count": self.page_count,
            "checks": [c.__dict__ for c in self.checks],
            "pages": self.pages,
            "low_confidence": {str(k): v for k, v in self.low_confidence.items()},
        }


def _sample_words(text: str, n: int = 3) -> list[str]:
    words = [w for w in re.findall(r"[^\W\d_]{4,}", text)]
    if not words:
        return []
    step = max(1, len(words) // n)
    return words[::step][:n]


def _render(page: fitz.Page, dpi: int) -> np.ndarray:
    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def visual_diff(ref: fitz.Page, out: fitz.Page) -> float:
    """Tỷ lệ điểm ảnh khác biệt đáng kể (>32/255) khi render cùng độ phân giải."""
    a, b = _render(ref, RENDER_DPI), _render(out, RENDER_DPI)
    if a.shape != b.shape:
        return 1.0
    return float((np.abs(a.astype(np.int16) - b.astype(np.int16)) > 32).mean())


def ocr_confidence(pdf: Path, pages: list[int], lang: str, tessdata: str, dpi: int = 200, jobs: int = 2) -> dict[int, dict]:
    """Chạy lại Tesseract (TSV) trên ảnh render của trang đã OCR để lấy độ tin cậy từng từ.
    Trả về {trang(1-based): {mean, words, boxes: [[x0,y0,x1,y1,conf]] (tỷ lệ 0..1)}}."""
    exe = tesseract_exe()
    if not exe or not pages:
        return {}
    rendered: list[tuple[int, bytes, int, int]] = []
    with fitz.open(str(pdf)) as doc:
        for p in pages:
            try:
                page = doc[p]
                pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), colorspace=fitz.csGRAY, alpha=False)
                rendered.append((p, pix.tobytes("png"), pix.width, pix.height))
            except Exception as e:  # noqa: BLE001
                log.warning("Không render được trang %s: %s", p + 1, e)

    cmd = [exe, "stdin", "stdout", "-l", lang, "--dpi", str(dpi), "--oem", "1"]
    if tessdata:
        cmd += ["--tessdata-dir", tessdata]
    cmd.append("tsv")

    def _run(item: tuple[int, bytes, int, int]) -> tuple[int, dict | None]:
        p, png_bytes, w_px, h_px = item
        try:
            res = subprocess.run(cmd, input=png_bytes, capture_output=True, timeout=600)
            rows = res.stdout.decode("utf8", "ignore").splitlines()[1:]
            confs, boxes = [], []
            for row in rows:
                c = row.split("\t")
                if len(c) < 12 or not c[11].strip():
                    continue
                conf = float(c[10])
                if conf < 0:
                    continue
                confs.append(conf)
                if conf < LOW_CONF and len(boxes) < 300:
                    x, y, w, h = (int(v) for v in c[6:10])
                    boxes.append([round(x / w_px, 4), round(y / h_px, 4),
                                  round((x + w) / w_px, 4), round((y + h) / h_px, 4), round(conf, 1)])
            if confs:
                return p + 1, {"mean": round(float(np.mean(confs)), 1), "words": len(confs),
                               "low_words": sum(1 for c in confs if c < LOW_CONF), "boxes": boxes}
        except Exception as e:  # noqa: BLE001
            log.warning("Không lấy được độ tin cậy trang %s: %s", p + 1, e)
        return p + 1, None

    out: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        for pno, val in pool.map(_run, rendered):
            if val:
                out[pno] = val
    return out


def validate(
    output: Path,
    expected_pages: int | None = None,
    reference: Path | None = None,
    ocr_pages: list[int] | None = None,
    lang: str = "vie+eng",
    tessdata: str = "",
    with_confidence: bool = True,
    jobs: int = 2,
    precomputed_confidence: dict[int, dict] | None = None,
) -> ValidationReport:
    rep = ValidationReport()
    # 1. mở được không
    try:
        doc = fitz.open(str(output))
        if doc.needs_pass:
            raise RuntimeError("PDF yêu cầu mật khẩu")
    except Exception as e:  # noqa: BLE001
        rep.add("Mở PDF", "fail", f"PDF đầu ra không mở được: {e}")
        return rep
    rep.add("Mở PDF", "ok", "PDF đầu ra mở được.")
    ref = None
    if reference is not None:
        try:
            ref = fitz.open(str(reference))
        except Exception:  # noqa: BLE001
            ref = None
    try:
        rep.page_count = doc.page_count
        # 2. số trang
        exp = expected_pages if expected_pages is not None else (ref.page_count if ref else None)
        if exp is not None:
            if doc.page_count == exp:
                rep.add("Số trang", "ok", f"{doc.page_count}/{exp} trang.")
            else:
                rep.add("Số trang", "fail", f"PDF đầu ra có {doc.page_count} trang, kỳ vọng {exp}.")
        # 3. kích thước trang
        if ref is not None and ref.page_count == doc.page_count:
            bad = [i + 1 for i in range(doc.page_count)
                   if abs(doc[i].rect.width - ref[i].rect.width) > 0.5 or abs(doc[i].rect.height - ref[i].rect.height) > 0.5
                   or doc[i].rotation != ref[i].rotation]
            rep.add("Kích thước/hướng trang", "fail" if bad else "ok",
                    f"Khác bản gốc ở trang: {bad[:20]}" if bad else "Kích thước và hướng mọi trang khớp bản gốc.")
        # 4. văn bản từng trang
        all_text, empty_pages, search_fail, dup_pages = [], [], [], []
        for i in range(doc.page_count):
            page = doc[i]
            text = page.get_text("text")
            words = page.get_text("words")
            n = len("".join(text.split()))
            all_text.append(text)
            info = {"page": i + 1, "chars": n, "words": len(words), "text_ok": n > 0}
            if n == 0:
                has_visual = bool(page.get_image_info()) or bool(page.get_drawings())
                info["possibly_missed"] = has_visual
                if has_visual:
                    empty_pages.append(i + 1)
            else:
                miss = [w for w in _sample_words(text) if not page.search_for(w)]
                if miss:
                    search_fail.append(i + 1)
                keys: dict = {}
                dup = 0
                for w in words:
                    k = (round(w[0] / 2), round(w[1] / 2), w[4])
                    keys[k] = keys.get(k, 0) + 1
                    if keys[k] > 1:
                        dup += 1
                info["duplicate_words"] = dup
                if dup > 10 and dup / max(len(words), 1) > 0.2:
                    dup_pages.append(i + 1)
            rep.pages.append(info)
        total = sum(p["chars"] for p in rep.pages)
        pages_with_text = sum(1 for p in rep.pages if p["text_ok"])
        rep.add("Trích xuất văn bản", "ok" if total else "warn",
                f"Trích xuất {total} ký tự từ {pages_with_text}/{doc.page_count} trang." if total
                else "Không trích xuất được văn bản nào (tài liệu có thể không chứa chữ).")
        rep.add("Tìm kiếm nội dung", "warn" if search_fail else "ok",
                f"Tìm kiếm thử không khớp ở trang {search_fail[:20]}." if search_fail
                else "Tìm kiếm thử các từ mẫu thành công.")
        rep.add("Trang có thể bị bỏ sót", "warn" if empty_pages else "ok",
                f"Trang có hình ảnh nhưng không có văn bản: {empty_pages[:30]} (kiểm tra xem có chữ cần nhận dạng không)."
                if empty_pages else "Không có trang nào chứa hình nhưng thiếu chữ.")
        rep.add("Trùng lặp lớp văn bản", "warn" if dup_pages else "ok",
                f"Nghi ngờ lớp chữ trùng lặp ở trang {dup_pages[:20]}." if dup_pages else "Không phát hiện trùng lặp lớp văn bản.")
        # 5. Unicode tiếng Việt
        full = "\n".join(all_text)
        repl = full.count("\ufffd") + sum(1 for c in full if 0xE000 <= ord(c) <= 0xF8FF)
        letters = [c for c in full if c.isalpha()]
        vi = sum(1 for c in letters if c in VI_DIACRITICS)
        nfc = unicodedata.is_normalized("NFC", full) if full else True
        problems = []
        if repl:
            problems.append(f"{repl} ký tự lỗi/không ánh xạ được")
        if not nfc:
            problems.append("có chuỗi dấu rời (chưa chuẩn hóa NFC; tìm kiếm có thể không khớp)")
        if "vie" in lang and len(letters) > 300 and vi / len(letters) < 0.005:
            problems.append("gần như không có chữ có dấu tiếng Việt (nếu tài liệu là tiếng Việt, hãy kiểm tra lại OCR)")
        rep.add("Unicode tiếng Việt", "warn" if problems else "ok",
                "; ".join(problems) if problems else f"Unicode hợp lệ ({vi} chữ có dấu tiếng Việt).")
        # 6. khác biệt hình ảnh
        if ref is not None and ref.page_count == doc.page_count:
            idx = list(range(doc.page_count))
            if len(idx) > MAX_VISUAL_PAGES:
                idx = [idx[int(k * (len(idx) - 1) / (MAX_VISUAL_PAGES - 1))] for k in range(MAX_VISUAL_PAGES)]
            diffs = {i + 1: visual_diff(ref[i], doc[i]) for i in idx}
            for p in rep.pages:
                if p["page"] in diffs:
                    p["visual_diff"] = round(diffs[p["page"]], 5)
            worst = {k: v for k, v in diffs.items() if v > 0.01}
            note = f" (mẫu {len(idx)}/{doc.page_count} trang)" if len(idx) < doc.page_count else ""
            rep.add("So sánh hình ảnh trước/sau", "warn" if worst else "ok",
                    (f"Khác biệt hình ảnh đáng kể ở trang {sorted(worst)[:20]} (render {RENDER_DPI} dpi)." if worst
                     else f"Hình ảnh khớp bản gốc ở cùng độ phân giải {RENDER_DPI} dpi{note}."))
        else:
            rep.add("So sánh hình ảnh trước/sau", "skip", "Không có bản gốc dạng PDF để so sánh hình ảnh.")
    finally:
        doc.close()
        if ref is not None:
            ref.close()

    # 7. độ tin cậy OCR
    if with_confidence and ocr_pages:
        conf = precomputed_confidence if precomputed_confidence is not None else ocr_confidence(
            output, ocr_pages, lang.replace("+", "+"), tessdata, jobs=jobs
        )
        rep.low_confidence = {p: v for p, v in conf.items() if v["boxes"]}
        if conf:
            weak = [p for p, v in conf.items() if v["mean"] < 80 or v["low_words"] / max(v["words"], 1) > 0.15]
            rep.add("Độ tin cậy OCR", "warn" if weak else "ok",
                    (f"Trang có độ tin cậy thấp: {weak[:20]}. Vùng nghi ngờ được đánh dấu trên bản xem trước. " if weak
                     else "Độ tin cậy trung bình tốt. ") + "Lưu ý: độ tin cậy không đảm bảo nội dung chính xác tuyệt đối.")
        else:
            rep.add("Độ tin cậy OCR", "skip", "Không lấy được dữ liệu độ tin cậy.")
    elif ocr_pages:
        rep.add("Độ tin cậy OCR", "skip", "Đã bỏ qua trong chế độ này.")
    return rep
