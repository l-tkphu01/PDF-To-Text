"""Phân tích PDF theo từng trang bằng PyMuPDF: lớp văn bản, ảnh, vùng ảnh có chữ cần OCR, chữ ký số."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

import fitz  # PyMuPDF

MIN_WORDS_FOR_TEXT = 3
GARBLED_RATIO = 0.10
MIN_IMAGE_AREA_RATIO = 0.04  # ảnh nhỏ hơn 4% trang bỏ qua (logo, icon)


class ProtectedDocument(Exception):
    """PDF yêu cầu mật khẩu. Hệ thống không vượt qua cơ chế bảo vệ."""


class InvalidPdf(Exception):
    pass


@dataclass
class PageAnalysis:
    index: int  # 0-based
    width: float
    height: float
    rotation: int
    chars: int
    words: int
    images: int
    image_area_ratio: float
    garbled_ratio: float
    page_type: str  # text | scan | mixed | garbled | blank
    ocr_regions: list[list[float]] = field(default_factory=list)  # [x0,y0,x1,y1] cần OCR (mixed)


@dataclass
class PdfAnalysis:
    page_count: int
    pages: list[PageAnalysis]
    doc_type: str  # text | scan | mixed | blank
    text_layer_status: str  # full | partial | none
    has_digital_signature: bool
    is_encrypted: bool
    recommended_method: str
    needs_ocr: bool

    def pages_of(self, *types: str) -> list[int]:
        return [p.index for p in self.pages if p.page_type in types]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["pages"] = [
            {k: v for k, v in p.items() if k != "ocr_regions"} | {"ocr_region_count": len(p["ocr_regions"])}
            for p in d["pages"]
        ]
        return d


def garbled_ratio(text: str) -> float:
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 0.0
    bad = 0
    for c in chars:
        o = ord(c)
        if c == "\ufffd" or 0xE000 <= o <= 0xF8FF or (o < 32) or 0x7F <= o <= 0x9F:
            bad += 1
    bad += text.count("(cid:") * 6
    return min(1.0, bad / len(chars))


def _rect_area(r: fitz.Rect) -> float:
    return max(0.0, r.width) * max(0.0, r.height)


def analyze_page(page: fitz.Page, index: int) -> PageAnalysis:
    text = page.get_text("text")
    words = page.get_text("words")
    n_chars = len("".join(text.split()))
    n_words = len(words)
    page_rect = page.rect
    page_area = max(_rect_area(page_rect), 1.0)

    infos = []
    try:
        infos = page.get_image_info()
    except Exception:  # noqa: BLE001
        infos = []
    big_images: list[fitz.Rect] = []
    covered = fitz.Rect()
    area_sum = 0.0
    for info in infos:
        r = fitz.Rect(info["bbox"]) & page_rect
        if r.is_empty:
            continue
        a = _rect_area(r)
        area_sum += a
        if a / page_area >= MIN_IMAGE_AREA_RATIO:
            big_images.append(r)
    image_ratio = min(1.0, area_sum / page_area)
    garble = garbled_ratio(text)
    has_text = n_words >= MIN_WORDS_FOR_TEXT

    # Vùng ảnh cần OCR: ảnh lớn mà số từ nằm trong ảnh quá ít so với diện tích,
    # hoặc ảnh chiếm phần lớn trang nhưng chữ gốc chỉ gom trong 1 góc nhỏ (< 18% diện tích ảnh, vd khối chữ ký số).
    regions: list[list[float]] = []
    for r in big_images:
        r_area = _rect_area(r)
        words_in = [w for w in words if r.x0 <= (w[0] + w[2]) / 2 <= r.x1 and r.y0 <= (w[1] + w[3]) / 2 <= r.y1]
        inside = len(words_in)
        localized_stamp = False
        if inside > 0 and r_area / page_area >= 0.45:
            u = fitz.Rect()
            for w in words_in:
                u |= fitz.Rect(w[:4])
            if (_rect_area(u) / max(r_area, 1.0)) < 0.18:
                localized_stamp = True
        if inside < max(3.0, r_area / 20000.0) or localized_stamp:
            regions.append([round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)])

    if has_text and garble > GARBLED_RATIO:
        ptype = "garbled"
    elif not has_text:
        has_vector = False
        try:
            has_vector = len(page.get_drawings()) > 0
        except Exception:  # noqa: BLE001
            pass
        ptype = "scan" if (infos or has_vector) else "blank"
        if n_words and regions:
            # có vài chữ lẻ (số trang, dấu) trên ảnh scan: ocrmypdf --skip-text sẽ bỏ qua trang
            # này, nên OCR theo vùng ảnh.
            ptype = "mixed"
        elif ptype == "scan":
            regions = []  # trang scan thuần: ocrmypdf xử lý toàn trang
    elif regions:
        ptype = "mixed"
    else:
        ptype = "text"
    return PageAnalysis(
        index=index,
        width=round(page_rect.width, 2),
        height=round(page_rect.height, 2),
        rotation=page.rotation,
        chars=n_chars,
        words=n_words,
        images=len(infos),
        image_area_ratio=round(image_ratio, 3),
        garbled_ratio=round(garble, 3),
        page_type=ptype,
        ocr_regions=regions,
    )


def has_signature(doc: fitz.Document) -> bool:
    try:
        for page in doc:
            for w in page.widgets() or []:
                if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE:
                    if getattr(w, "is_signed", False) or w.field_value:
                        return True
                    v = doc.xref_get_key(w.xref, "V")
                    if v and v[0] not in ("null", ""):
                        return True
        cat = doc.pdf_catalog()
        if cat:
            af = doc.xref_get_key(cat, "AcroForm/SigFlags")
            if af and af[0] == "int" and (int(af[1]) & 1):
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


def analyze_pdf(path: Path) -> PdfAnalysis:
    try:
        doc = fitz.open(str(path))
    except Exception as e:  # noqa: BLE001
        raise InvalidPdf(f"Không thể mở PDF: {e}") from e
    try:
        if doc.needs_pass:
            raise ProtectedDocument("PDF được bảo vệ bằng mật khẩu. Hệ thống không vượt qua cơ chế bảo vệ tài liệu.")
        if doc.page_count == 0:
            raise InvalidPdf("PDF không có trang nào.")
        pages = [analyze_page(doc[i], i) for i in range(doc.page_count)]
        signed = has_signature(doc)
        encrypted = bool(doc.is_encrypted)
    finally:
        doc.close()

    types = {p.page_type for p in pages}
    content_pages = [p for p in pages if p.page_type != "blank"]
    if not content_pages:
        doc_type = "blank"
    elif types <= {"text", "blank"}:
        doc_type = "text"
    elif types <= {"scan", "blank"}:
        doc_type = "scan"
    else:
        doc_type = "mixed"

    good = sum(1 for p in content_pages if p.page_type in ("text", "mixed"))
    if not content_pages or good == 0:
        status = "none"
    elif good == len(content_pages) and all(p.page_type == "text" for p in content_pages):
        status = "full"
    else:
        status = "partial"

    needs_ocr = any(p.page_type in ("scan", "mixed", "garbled") for p in pages)
    if not needs_ocr:
        method = "Giữ nguyên PDF (đã có lớp văn bản tốt, không OCR)"
    elif doc_type == "scan":
        method = "OCR bằng OCRmyPDF + Tesseract (thêm lớp chữ trong suốt)"
    else:
        method = "Hỗn hợp: giữ lớp văn bản tốt, chỉ OCR trang/vùng ảnh còn thiếu hoặc lỗi"
    return PdfAnalysis(
        page_count=len(pages),
        pages=pages,
        doc_type=doc_type,
        text_layer_status=status,
        has_digital_signature=signed,
        is_encrypted=encrypted,
        recommended_method=method,
        needs_ocr=needs_ocr,
    )
