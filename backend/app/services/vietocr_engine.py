"""Engine OCR chuyên tiếng Việt: RapidOCR (PaddleOCR PP-OCRv4 DBNet) + VietOCR (Transformer / Seq2Seq).

Hoạt động hoàn toàn cục bộ, miễn phí, mã nguồn mở.
- Giữ nguyên 100% hình ảnh và khổ trang của PDF gốc (chỉ chèn lớp văn bản trong suốt render_mode=3).
- Cắt sát lề dọc theo nét mực thật và tự động chia dòng dài theo khe trắng giữa các từ để tránh ép dẹt gây nuốt chữ.
- Làm sạch dải dấu chấm điền biểu mẫu thuần túy ở chân dòng để tránh ảo giác lặp chữ.
- Sắp xếp dòng theo đúng thứ tự đọc tự nhiên (từ trên xuống dưới, hỗ trợ khối 2 cột, không cắt đôi bảng nhiều cột).
- Không tạo trùng lặp trên trang hỗn hợp (bỏ qua vùng đã có chữ điện tử).
- Ở chế độ cân bằng (vgg_seq2seq), tự động đọc lại riêng các đoạn có dấu hiệu lặp chữ hoặc độ tin cậy thấp bằng vgg_transformer.
"""
from __future__ import annotations

import copy
import logging
import os
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import fitz
import numpy as np
from PIL import Image

log = logging.getLogger(__name__)
Progress = Callable[[str, str], None]

# Bảng font Unicode ưu tiên dùng cho lớp chữ trong suốt (render_mode=3)
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
)

LOW_CONF_PROB = 0.72  # Ngưỡng xác suất dòng VietOCR bị đánh dấu cần đối chiếu
FALLBACK_CONF_PROB = 0.76  # Dưới ngưỡng này (hoặc lặp chữ), chế độ cân bằng tự đọc lại bằng vgg_transformer
MAX_CHUNK_RATIO = 12.2  # Tỷ lệ rộng/cao tối đa mỗi đoạn chữ đưa vào VietOCR (~<= 390px khi cao 32px)


class VietOcrUnavailable(Exception):
    """Chưa cài đặt rapidocr-onnxruntime / torch / vietocr hoặc thiếu trọng số."""


@dataclass
class VietOcrResult:
    warnings: list[str]
    confidence: dict[int, dict]  # trang(1-based) -> {mean, words, low_words, boxes}
    lines_added: int
    model_used: str
    fallback_chunks: int = 0


def find_unicode_font() -> str:
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return p
    raise VietOcrUnavailable("Không tìm thấy font Unicode (DejaVuSans / LiberationSans / Arial) để nhúng lớp chữ.")


def vietocr_info(weights_dir: str = "") -> dict:
    """Kiểm tra nhanh khả năng sẵn sàng của RapidOCR + VietOCR (không tải model về RAM)."""
    try:
        import rapidocr_onnxruntime  # noqa: F401
        import torch  # noqa: F401
        import vietocr  # noqa: F401
    except Exception:  # noqa: BLE001
        return {"available": False, "models": []}
    weights_dir = weights_dir or os.environ.get("VIETOCR_WEIGHTS_DIR", "")
    models: list[str] = []
    if weights_dir:
        wd = Path(weights_dir)
        for name in ("vgg_seq2seq", "vgg_transformer"):
            if (wd / f"{name}.pth").exists():
                models.append(name)
    return {"available": True, "models": models}


def _patch_pillow_compat() -> None:
    """VietOCR 0.3.13 dùng Image.ANTIALIAS vốn đã bị gỡ từ Pillow 10+."""
    if not hasattr(Image, "ANTIALIAS"):
        Image.ANTIALIAS = Image.Resampling.LANCZOS  # type: ignore[attr-defined]


def _resolve_weights(model_name: str, weights_dir: str) -> tuple[str, str, list[str]]:
    """Tìm file trọng số cục bộ (tránh tải mạng lúc runtime). Trả về (model_name, weights_path_or_url, warns)."""
    warns: list[str] = []
    weights_dir = weights_dir or os.environ.get("VIETOCR_WEIGHTS_DIR", "")
    wd = Path(weights_dir) if weights_dir else None
    if wd and wd.exists():
        cand = wd / f"{model_name}.pth"
        if cand.exists() and cand.stat().st_size > 1_000_000:
            return model_name, str(cand), warns
        # Dự phòng sang model còn lại nếu có sẵn cục bộ
        alt = "vgg_seq2seq" if model_name == "vgg_transformer" else "vgg_transformer"
        cand_alt = wd / f"{alt}.pth"
        if cand_alt.exists() and cand_alt.stat().st_size > 1_000_000:
            warns.append(f"Không có trọng số cục bộ {model_name}; dùng {alt}.")
            return alt, str(cand_alt), warns
    return model_name, "", warns


_VIETOCR_VOCAB = (
    "aAàÀảẢãÃáÁạẠăĂằẰẳẲẵẴắẮặẶâÂầẦẩẨẫẪấẤậẬbBcCdDđĐ"
    "eEèÈẻẺẽẼéÉẹẸêÊềỀểỂễỄếẾệỆfFgGhHiIìÌỉỈĩĨíÍịỊjJkKlLmMnN"
    "oOòÒỏỎõÕóÓọỌôÔồỒổỔỗỖốỐộỘơƠờỜởỞỡỠớỚợỢpPqQrRsStT"
    "uUùÙủỦũŨúÚụỤưƯừỪửỬữỮứỨựỰvVwWxXyYỳỲỷỶỹỸýÝỵỴzZ"
    "0123456789!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~ "
)

# Cấu hình VietOCR nhúng sẵn để chạy 100% offline (không gọi mạng tới vocr.vn lấy YAML lúc chạy)
_OFFLINE_MODEL_CONFIGS: dict[str, dict] = {
    "vgg_seq2seq": {
        "vocab": _VIETOCR_VOCAB,
        "device": "cpu",
        "seq_modeling": "seq2seq",
        "transformer": {
            "encoder_hidden": 256,
            "decoder_hidden": 256,
            "img_channel": 256,
            "decoder_embedded": 256,
            "dropout": 0.1,
        },
        "dataset": {"image_height": 32, "image_min_width": 32, "image_max_width": 512},
        "predictor": {"beamsearch": False},
        "quiet": True,
        "backbone": "vgg19_bn",
        "cnn": {
            "pretrained": False,
            "ss": [[2, 2], [2, 2], [2, 1], [2, 1], [1, 1]],
            "ks": [[2, 2], [2, 2], [2, 1], [2, 1], [1, 1]],
            "hidden": 256,
        },
        "weights": "https://vocr.vn/data/vietocr/vgg_seq2seq.pth",
    },
    "vgg_transformer": {
        "vocab": _VIETOCR_VOCAB,
        "device": "cpu",
        "seq_modeling": "transformer",
        "transformer": {
            "d_model": 256,
            "nhead": 8,
            "num_encoder_layers": 6,
            "num_decoder_layers": 6,
            "dim_feedforward": 2048,
            "max_seq_length": 1024,
            "pos_dropout": 0.1,
            "trans_dropout": 0.1,
        },
        "dataset": {"image_height": 32, "image_min_width": 32, "image_max_width": 512},
        "predictor": {"beamsearch": False},
        "quiet": True,
        "backbone": "vgg19_bn",
        "cnn": {
            "pretrained": False,
            "ss": [[2, 2], [2, 2], [2, 1], [2, 1], [1, 1]],
            "ks": [[2, 2], [2, 2], [2, 1], [2, 1], [1, 1]],
            "hidden": 256,
        },
        "weights": "https://vocr.vn/data/vietocr/vgg_transformer.pth",
    },
}


def _load_predictor(model_name: str, local_weights: str):
    _patch_pillow_compat()
    from vietocr.tool.config import Cfg
    from vietocr.tool.predictor import Predictor

    if model_name in _OFFLINE_MODEL_CONFIGS:
        cfg = Cfg(copy.deepcopy(_OFFLINE_MODEL_CONFIGS[model_name]))
    else:
        cfg = Cfg.load_config_from_name(model_name)
    cfg["device"] = "cpu"
    cfg["cnn"]["pretrained"] = False  # Không tải VGG19 ImageNet từ mạng; checkpoint đã chứa đủ trọng số
    cfg["predictor"]["beamsearch"] = False
    if local_weights:
        cfg["weights"] = local_weights
    return Predictor(cfg)


def _load_engines(model_name: str, weights_dir: str, jobs: int):
    _patch_pillow_compat()
    try:
        import torch
        import vietocr  # noqa: F401
        from rapidocr_onnxruntime import RapidOCR
    except Exception as e:  # noqa: BLE001
        raise VietOcrUnavailable(f"Thiếu thư viện VietOCR / RapidOCR: {e}") from e

    threads = max(2, min(8, os.cpu_count() or 4))
    torch.set_num_threads(threads)
    det = RapidOCR(
        use_det=True,
        use_cls=False,
        use_rec=False,
        det_limit_type="max",
        det_limit_side_len=1280,
        det_box_thresh=0.45,
        det_unclip_ratio=1.6,
        intra_op_num_threads=min(4, threads),
    )
    resolved_model, local_weights, warns = _resolve_weights(model_name, weights_dir)
    predictor = _load_predictor(resolved_model, local_weights)
    return det, predictor, resolved_model, warns


def _sort_reading_order(rects: list[tuple[float, float, float, float]], page_w: float) -> list[tuple[float, float, float, float]]:
    """Sắp xếp hộp văn bản theo thứ tự đọc tự nhiên từ trên xuống dưới, từ trái sang phải.
    Tự động gom khối 2 cột rõ ràng (ví dụ Nơi nhận / Khối ký tên) nhưng KHÔNG cắt đôi bảng nhiều cột (>= 3 cột)."""
    if len(rects) <= 1:
        return list(rects)
    # 1. Gom các hộp chồng lấp theo trục Y thành từng hàng (chặn ghép 2 hộp chồng lấp ngang vì đó là 2 dòng kề cùng cột)
    by_y = sorted(rects, key=lambda r: ((r[1] + r[3]) * 0.5, r[0]))
    rows: list[list[tuple[float, float, float, float]]] = []
    for r in by_y:
        rh = max(r[3] - r[1], 1.0)
        rw = max(r[2] - r[0], 1.0)
        placed = False
        for row in reversed(rows[-4:]):
            # Nếu hộp chồng lấp ngang đáng kể với hộp đã có trong hàng -> là dòng phía dưới cùng cột, không ghép cùng hàng
            if any(
                min(x[2], r[2]) - max(x[0], r[0]) > 0.20 * min(max(x[2] - x[0], 1.0), rw)
                for x in row
            ):
                continue
            ry0 = min(x[1] for x in row)
            ry1 = max(x[3] for x in row)
            overlap = min(ry1, r[3]) - max(ry0, r[1])
            if overlap >= 0.45 * min(rh, max(ry1 - ry0, 1.0)):
                row.append(r)
                placed = True
                break
        if not placed:
            rows.append([r])
    for row in rows:
        row.sort(key=lambda r: r[0])
    rows.sort(key=lambda row: min(r[1] for r in row))

    # 2. Nếu có đoạn >= 4 hàng liên tiếp tách hẳn thành 2 cột trái/phải qua một khe trắng dọc rõ ràng
    #    (dò linh hoạt trong vùng 42%..66% chiều rộng trang để khớp cả khối Nơi nhận / TM. CHÍNH PHỦ)
    #    VÀ không phải bảng nhiều cột (>= 3 ô trên nhiều hàng), đọc hết cột trái rồi sang cột phải để giữ mạch cho RAG.
    gutter_half = page_w * 0.015
    split_candidates = tuple(page_w * r for r in (0.50, 0.54, 0.58, 0.62, 0.65, 0.46, 0.42))

    def _is_split_at(row: list[tuple[float, float, float, float]], mid: float) -> bool:
        has_l = has_r = False
        for x0, _, x1, _ in row:
            if x0 < mid - gutter_half and x1 > mid + gutter_half:
                return False  # Hộp băng ngang khe -> không phải 2 cột tại vị trí mid này
            if x1 <= mid + gutter_half:
                has_l = True
            if x0 >= mid - gutter_half:
                has_r = True
        return has_l or has_r

    def _has_both_at(row: list[tuple[float, float, float, float]], mid: float) -> bool:
        return any(x1 <= mid + gutter_half for x0, _, x1, _ in row) and any(x0 >= mid - gutter_half for x0, _, x1, _ in row)

    ordered: list[tuple[float, float, float, float]] = []
    i = 0
    while i < len(rows):
        best_mid: float | None = None
        best_j = i
        best_score = (-1, -1)
        for mid in split_candidates:
            if not _is_split_at(rows[i], mid):
                continue
            j = i
            while j < len(rows) and _is_split_at(rows[j], mid):
                j += 1
            block = rows[i:j]
            both_count = sum(1 for row in block if _has_both_at(row, mid))
            multi_cell_rows = sum(1 for row in block if len(row) >= 3)
            has_wide_table_row = any(len(row) >= 4 for row in block)
            if len(block) >= 4 and both_count >= 2 and not has_wide_table_row and multi_cell_rows < 2:
                score = (both_count, len(block))
                if score > best_score:
                    best_score = score
                    best_mid = mid
                    best_j = j
        if best_mid is not None:
            block = rows[i:best_j]
            left = [r for row in block for r in row if r[2] <= best_mid + gutter_half]
            right = [r for row in block for r in row if r[0] >= best_mid - gutter_half and r[2] > best_mid + gutter_half]
            ordered.extend(left)
            ordered.extend(right)
            i = best_j
            continue
        ordered.extend(rows[i])
        i += 1
    return ordered


def _overlaps_existing(rect_pdf: fitz.Rect, existing: list[fitz.Rect]) -> bool:
    """Trả về True nếu vùng phát hiện trùng đáng kể với chữ điện tử đã có sẵn (tránh lặp chữ)."""
    if not existing:
        return False
    area = max(rect_pdf.width * rect_pdf.height, 1.0)
    covered = 0.0
    for er in existing:
        inter = rect_pdf & er
        if not inter.is_empty:
            covered += inter.width * inter.height
    return covered / area >= 0.40


def _looks_like_noise(crop_rgb: np.ndarray) -> bool:
    """Loại bỏ hộp quá nhỏ hoặc chỉ chứa 1 hàng dấu chấm/đường kẻ rất mỏng (không có nét chữ thật)."""
    h, w = crop_rgb.shape[:2]
    if h < 6 or w < 6:
        return True
    gray = crop_rgb.mean(axis=2)
    bg = float(np.percentile(gray, 75))
    if bg < 80:
        return False
    ink = gray < min(185.0, bg - 35.0)
    if int(ink.sum()) < 8:
        return True
    rows_with_ink = np.where(ink.any(axis=1))[0]
    if len(rows_with_ink) == 0:
        return True
    ink_span = int(rows_with_ink[-1] - rows_with_ink[0]) + 1
    if ink_span <= 5 and w > max(ink_span * 8, 40):
        return True
    return False


def _tight_vertical_crop(img: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    """Cắt sát lề dọc theo nét mực thật của dòng chữ (giữ đủ dấu mũ/hỏi/ngã nhưng không phí ~30% chiều cao cho lề trắng).
    Giúp tăng độ phân giải thực cho dấu tiếng Việt khi VietOCR chuẩn hóa ảnh về chiều cao 32px."""
    H, W = img.shape[:2]
    h = max(y1 - y0, 1.0)
    pad_x = max(8, int(h * 0.28))
    search_py = max(4, int(h * 0.14))
    cx0, cy0 = max(0, int(x0) - pad_x), max(0, int(y0) - search_py)
    cx1, cy1 = min(W, int(x1) + pad_x), min(H, int(y1) + search_py)
    crop = img[cy0:cy1, cx0:cx1]
    if crop.size == 0:
        return crop
    gray = crop.mean(axis=2)
    bg = float(np.percentile(gray, 80))
    if bg < 80:
        return crop
    ink = gray < min(195.0, bg - 30.0)
    row_ink = ink.sum(axis=1)
    ch, cw = crop.shape[:2]
    core_top = max(0, int(y0) - cy0)
    core_bot = min(ch - 1, int(y1) - cy0)
    # Đường kẻ bảng ngang đặc trưng là băng mực rất mỏng (<= 4px) chạy gần suốt bề ngang hộp (>= 88% cw)
    border_row = np.zeros(ch, dtype=bool)
    if cw >= 60:
        hi = row_ink >= int(cw * 0.88)
        r = 0
        while r < ch:
            if not hi[r]:
                r += 1
                continue
            rs = r
            while r < ch and hi[r]:
                r += 1
            if (r - rs) <= 4:
                border_row[rs:r] = True

    # Tìm đỉnh thân chữ chính quanh tâm hộp DBNet để loại bỏ phần nét chữ tràn từ dòng trên/dưới (do unclip_ratio)
    core_h = max(1, core_bot - core_top + 1)
    mid_lo = min(core_bot, core_top + core_h // 4)
    mid_hi = max(mid_lo, core_bot - core_h // 4)
    masked_row_ink = np.where(~border_row, row_ink, 0)
    center_slice = masked_row_ink[mid_lo : mid_hi + 1]
    if len(center_slice) == 0 or int(center_slice.max()) == 0:
        non_border = np.where((row_ink > 0) & (~border_row))[0]
        ink_rows = non_border if len(non_border) > 0 else np.where(row_ink > 0)[0]
        if len(ink_rows) == 0:
            return crop
        top, bot = int(ink_rows[0]), int(ink_rows[-1])
    else:
        peak_y = mid_lo + int(np.argmax(center_slice))
        peak_val = float(masked_row_ink[peak_y])
        # Đo chiều cao dải thân chữ chính (nơi mật độ mực > 22% đỉnh) quanh peak_y
        body_top = peak_y
        while body_top > 0 and not border_row[body_top - 1] and row_ink[body_top - 1] > peak_val * 0.22:
            body_top -= 1
        body_bot = peak_y
        while body_bot + 1 < ch and not border_row[body_bot + 1] and row_ink[body_bot + 1] > peak_val * 0.22:
            body_bot += 1
        body_h = max(8, body_bot - body_top + 1)
        # Mở rộng lấy trọn dấu tiếng Việt nhưng dừng tại thung lũng liên dòng nếu phía bên kia mật độ mực bật lại >= 38% đỉnh (dòng chữ kề!)
        max_accent_gap = max(3, min(6, int(body_h * 0.18)))
        valley_hi = peak_val * 0.22
        second_line_thresh = max(8.0, peak_val * 0.38)

        top = body_top
        gap = 0
        in_valley = False
        valley_val = peak_val
        valley_y = body_top
        for r in range(body_top - 1, -1, -1):
            if border_row[r]:
                if in_valley:
                    top = valley_y
                break
            v = float(row_ink[r])
            if v == 0:
                gap += 1
                in_valley = True
                if 0 < valley_val:
                    valley_val = 0.0
                    valley_y = r
                if gap > max_accent_gap:
                    break
            else:
                gap = 0
                if v <= valley_hi:
                    in_valley = True
                    if v <= valley_val:
                        valley_val = v
                        valley_y = r
                    top = r
                elif in_valley and valley_val <= peak_val * 0.20 and v >= second_line_thresh:
                    # Đỉnh mực của dòng chữ phía trên tràn vào hộp DBNet -> cắt gọn ngay tại đáy thung lũng
                    top = valley_y
                    break
                else:
                    top = r

        bot = body_bot
        gap = 0
        in_valley = False
        valley_val = peak_val
        valley_y = body_bot
        for r in range(body_bot + 1, ch):
            if border_row[r]:
                if in_valley:
                    bot = valley_y
                break
            v = float(row_ink[r])
            if v == 0:
                gap += 1
                in_valley = True
                if 0 < valley_val:
                    valley_val = 0.0
                    valley_y = r
                if gap > max_accent_gap:
                    break
            else:
                gap = 0
                if v <= valley_hi:
                    in_valley = True
                    if v <= valley_val:
                        valley_val = v
                        valley_y = r
                    bot = r
                elif in_valley and valley_val <= peak_val * 0.20 and v >= second_line_thresh:
                    # Đỉnh mực của dòng chữ phía dưới tràn vào hộp DBNet -> cắt gọn ngay tại đáy thung lũng
                    bot = valley_y
                    break
                else:
                    bot = r

    t0 = max(0, top - 2)
    b0 = min(ch, bot + 3)
    if (b0 - t0) < 8:
        t0 = max(0, core_top - 2)
        b0 = min(ch, core_bot + 3)
    return crop[t0:b0, :]


def _mask_dot_leaders(crop_rgb: np.ndarray) -> np.ndarray:
    """Làm sạch dải dấu chấm điền biểu mẫu (......) hoặc gạch chân dài (______) thuần túy ở chân dòng
    để tránh mô hình OCR sinh ảo giác lặp chữ; giữ nguyên mọi chữ cái, số và dấu câu thông thường (kể cả '...')."""
    h, w = crop_rgb.shape[:2]
    min_run = max(55, int(h * 2.6))
    if h < 12 or w < min_run:
        return crop_rgb
    gray = crop_rgb.mean(axis=2)
    bg = float(np.percentile(gray, 80))
    if bg < 80:
        return crop_rgb
    ink = gray < min(195.0, bg - 25.0)
    upper_end = max(4, int(h * 0.54))
    upper_ink = ink[:upper_end, :].any(axis=0)
    max_dot_span = max(5, int(h * 0.24))

    out: np.ndarray | None = None
    bg_val = int(min(255, max(200, bg)))
    x = 0
    while x < w:
        if upper_ink[x]:
            x += 1
            continue
        start = x
        while x < w and not upper_ink[x]:
            x += 1
        if (x - start) < min_run:
            continue
        sub = ink[:, start:x]
        if int(sub.sum()) < 6:
            continue
        ys = np.where(sub.any(axis=1))[0]
        if len(ys) == 0:
            continue
        if (int(ys[-1]) - int(ys[0]) + 1) <= max_dot_span and int(ys[0]) >= int(h * 0.52):
            if out is None:
                out = crop_rgb.copy()
            # Chừa 2px biên để không chạm chân chữ hoặc dấu ':' / '/' kế bên
            m0 = min(x, start + 2)
            m1 = max(m0, x - 2)
            out[:, m0:m1] = bg_val
    return out if out is not None else crop_rgb


def _trim_and_pad_x(seg: np.ndarray, bg_val: int, pad: int) -> np.ndarray:
    """Cắt bớt lề trắng thừa 2 bên của đoạn chữ rồi đệm lại khoảng trắng chuẩn."""
    gray = seg.mean(axis=2)
    ink = gray < min(200.0, float(bg_val) - 25.0)
    cols = np.where(ink.any(axis=0))[0]
    if len(cols) == 0:
        return seg
    tight = seg[:, int(cols[0]) : int(cols[-1]) + 1]
    return np.pad(tight, ((0, 0), (pad, pad), (0, 0)), mode="constant", constant_values=bg_val)


def _find_zero_gaps(col_ink: np.ndarray) -> list[tuple[int, int, int]]:
    gaps: list[tuple[int, int, int]] = []
    in_gap = False
    gs = 0
    for x, v in enumerate(col_ink):
        if v == 0:
            if not in_gap:
                in_gap = True
                gs = x
        else:
            if in_gap:
                gaps.append((gs, x, x - gs))
                in_gap = False
    if in_gap:
        gaps.append((gs, len(col_ink), len(col_ink) - gs))
    return gaps


def _split_wide_crop(crop_rgb: np.ndarray, max_ratio: float = MAX_CHUNK_RATIO) -> list[np.ndarray]:
    """Tự động cắt dòng chữ dài (vượt khung chuẩn 512px của VietOCR) tại khe trắng tự nhiên giữa các từ.
    Tránh ép dẹt dòng A4 gấp 2-2.5 lần gây nuốt chữ giữa dòng; loại bỏ các đoạn chỉ chứa nhiễu/dấu chấm."""
    h, w = crop_rgb.shape[:2]
    if h < 6 or w < 6:
        return []
    gray = crop_rgb.mean(axis=2)
    bg = float(np.percentile(gray, 80))
    if bg < 80:
        return [] if _looks_like_noise(crop_rgb) else [crop_rgb]
    bg_val = int(min(255, max(200, bg)))
    text_h = max(12, h - 4)
    pad = max(6, int(text_h * 0.28))

    trimmed = _trim_and_pad_x(crop_rgb, bg_val, pad)
    h, w = trimmed.shape[:2]
    max_w = int(h * max_ratio)
    if w <= max_w:
        return [] if _looks_like_noise(trimmed) else [trimmed]

    ink = trimmed.mean(axis=2) < min(200.0, bg - 25.0)
    gaps = _find_zero_gaps(ink.sum(axis=0))
    if len(gaps) < 2 and h >= 12:
        gaps = _find_zero_gaps(ink[2:-2, :].sum(axis=0))

    min_word_gap = max(4, int(text_h * 0.16))
    min_step = max(16, int(h * 2.5))
    raw_chunks: list[np.ndarray] = []
    start = 0
    while w - start > max_w:
        lo = start + int(h * 4.5)
        hi = start + max_w
        cands = [g for g in gaps if lo <= (g[0] + g[1]) // 2 <= hi and g[2] >= min_word_gap]
        if cands:
            best_w = max(g[2] for g in cands)
            wide_cands = [g for g in cands if g[2] >= max(min_word_gap, int(best_w * 0.55))]
            chosen = wide_cands[-1]
            cut = (chosen[0] + chosen[1]) // 2
        else:
            any_cands = [g for g in gaps if lo <= (g[0] + g[1]) // 2 <= hi and g[2] >= 2]
            if any_cands:
                chosen = max(any_cands, key=lambda g: g[2])
                cut = (chosen[0] + chosen[1]) // 2
            else:
                break
        if cut <= start + min_step:
            break
        raw_chunks.append(_trim_and_pad_x(trimmed[:, start:cut], bg_val, pad))
        start = cut
    raw_chunks.append(_trim_and_pad_x(trimmed[:, start:w], bg_val, pad))
    return [seg for seg in raw_chunks if not _looks_like_noise(seg)]


_CHAR_LOOP_RE = re.compile(r"([^\W\d_])\1{6,}|([^\W\d_]{2,5})\2{3,}", re.IGNORECASE)


def _has_repetition_loop(text: str) -> bool:
    """Phát hiện chuỗi lặp từ hoặc lặp ký tự bất thường từ bộ giải mã OCR (tổng quát, không phụ thuộc từ khóa)."""
    raw = text or ""
    if _CHAR_LOOP_RE.search(raw):
        return True
    words = [w.strip(".,;:!?()[]\"'-/").lower() for w in raw.split()]
    words = [w for w in words if w]
    n = len(words)
    if n < 4:
        return False
    for gram in (1, 2, 3, 4):
        need = 4 if gram == 1 else 3
        if n < gram * need:
            continue
        for i in range(0, n - gram * need + 1):
            pat = words[i : i + gram]
            reps = 1
            j = i + gram
            while j + gram <= n and words[j : j + gram] == pat:
                reps += 1
                j += gram
            if reps >= need:
                return True
    if n >= 10 and (len(set(words)) / n) < 0.40:
        return True
    return False


def _trim_repetition_tail(text: str) -> str:
    """Cắt bỏ phần đuôi lặp từ hoặc lặp ký tự liền nhau (ví dụ '...ingangengeng...eeeee') nếu vẫn còn sau fallback."""
    tokens = (text or "").split()
    norm = [t.strip(".,;:!?()[]\"'-/").lower() for t in tokens]
    n = len(tokens)
    for gram in (1, 2, 3, 4):
        need = 4 if gram == 1 else 3
        if n < gram * need:
            continue
        for i in range(0, n - gram * need + 1):
            pat = norm[i : i + gram]
            if not any(pat):
                continue
            reps = 1
            j = i + gram
            while j + gram <= n and norm[j : j + gram] == pat:
                reps += 1
                j += gram
            if reps >= need:
                tokens = tokens[:i]
                break
        else:
            continue
        break

    # Kiểm tra lặp ký tự bên trong một từ không dấu cách (như 'năm.....ingangengeng...eeeee')
    cleaned_tokens: list[str] = []
    for tok in tokens:
        m = _CHAR_LOOP_RE.search(tok)
        if not m:
            cleaned_tokens.append(tok)
            continue
        prefix = tok[: m.start()]
        # Nếu trước phần lặp có dải dấu chấm nối (vd: 'năm.....ingang...'), giữ nguyên phần chữ sạch trước dấu chấm
        dot_cut = re.search(r"\.{2,}", prefix)
        if dot_cut:
            prefix = prefix[: dot_cut.start()]
        else:
            prefix = re.sub(r"[^\W\d_]+$", "", prefix)
        prefix = prefix.strip(".,;:-_ ")
        if prefix:
            cleaned_tokens.append(prefix)
        break
    return " ".join(cleaned_tokens).strip()


def ocr_pdf_vietocr(
    src: Path,
    dst: Path,
    pages: list[int],
    model_name: str = "vgg_seq2seq",
    weights_dir: str = "",
    jobs: int = 2,
    skip_existing_words: bool = True,
    progress: Progress | None = None,
) -> VietOcrResult:
    """Chạy RapidOCR (DBNet) + VietOCR cho danh sách trang 0-based, chèn lớp chữ trong suốt Unicode NFC.
    - Cắt sát lề dọc theo mực thật và cắt dòng dài tại khe trắng giữa các từ để tránh nuốt chữ/mất dấu.
    - Làm sạch dải dấu chấm điền biểu mẫu thuần túy ở chân dòng.
    - Chế độ cân bằng (vgg_seq2seq) tự động đọc lại riêng các đoạn lặp chữ hoặc độ tin cậy thấp bằng vgg_transformer.
    - Không nén lại ảnh gốc, không thay đổi hình thức trang PDF."""
    progress = progress or (lambda s, m: None)
    shutil.copyfile(src, dst)
    if not pages:
        return VietOcrResult([], {}, 0, model_name)

    font_path = find_unicode_font()
    font_obj = fitz.Font(fontfile=font_path)
    det, predictor, resolved_model, warns = _load_engines(model_name, weights_dir, jobs)

    # Chuẩn bị bộ dự phòng vgg_transformer (chỉ nạp vào RAM khi thực sự có đoạn bị lặp hoặc độ tin cậy thấp)
    fallback_predictor = None
    fallback_weights = ""
    if resolved_model == "vgg_seq2seq":
        fb_name, fb_path, _ = _resolve_weights("vgg_transformer", weights_dir)
        if fb_name == "vgg_transformer" and fb_path:
            fallback_weights = fb_path
    fallback_chunks_used = 0

    dpi = 200 if resolved_model == "vgg_seq2seq" else 220
    scale = dpi / 72.0
    target_pages = sorted(set(pages))
    total = len(target_pages)

    doc = fitz.open(str(dst))
    confidence: dict[int, dict] = {}
    total_lines = 0
    try:
        for idx, pno in enumerate(target_pages, start=1):
            if pno >= doc.page_count:
                continue
            progress("ocr", f"Đang nhận dạng OCR (VietOCR – {resolved_model}) trang {idx}/{total}")
            page = doc[pno]
            existing = [fitz.Rect(w[:4]) for w in page.get_text("words")] if skip_existing_words else []

            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
            H, W = img.shape[:2]

            raw_boxes, _ = det(img, use_det=True, use_cls=False, use_rec=False)
            if not raw_boxes:
                continue

            rects_px: list[tuple[float, float, float, float]] = []
            for b in raw_boxes:
                xs = [float(pt[0]) for pt in b]
                ys = [float(pt[1]) for pt in b]
                x0, y0, x1, y1 = max(0.0, min(xs)), max(0.0, min(ys)), min(float(W), max(xs)), min(float(H), max(ys))
                if (x1 - x0) < 6 or (y1 - y0) < 8:
                    continue
                r_pdf = fitz.Rect(x0 / scale, y0 / scale, x1 / scale, y1 / scale)
                if skip_existing_words and _overlaps_existing(r_pdf, existing):
                    continue
                rects_px.append((x0, y0, x1, y1))

            if not rects_px:
                continue

            rects_px = _sort_reading_order(rects_px, float(W))

            chunk_imgs: list[Image.Image] = []
            chunk_line_idx: list[int] = []
            kept_rects: list[tuple[float, float, float, float]] = []
            for x0, y0, x1, y1 in rects_px:
                crop_arr = _tight_vertical_crop(img, x0, y0, x1, y1)
                if _looks_like_noise(crop_arr):
                    continue
                cleaned = _mask_dot_leaders(crop_arr)
                parts = _split_wide_crop(cleaned)
                if not parts:
                    continue
                rx0, rx1 = x0, x1
                if cleaned is not crop_arr:
                    # Co khung chữ khớp phần chữ thật còn lại sau khi xóa dải dấu chấm cuối dòng
                    cgray = cleaned.mean(axis=2)
                    cbg = float(np.percentile(cgray, 80))
                    ccols = np.where((cgray < min(200.0, cbg - 25.0)).any(axis=0))[0]
                    if len(ccols) > 0:
                        cx0 = max(0, int(x0) - max(8, int(max(y1 - y0, 1.0) * 0.28)))
                        nx0 = max(x0, float(cx0 + int(ccols[0])))
                        nx1 = min(x1, float(cx0 + int(ccols[-1]) + 1))
                        if nx1 - nx0 >= 6:
                            rx0, rx1 = nx0, nx1
                lidx = len(kept_rects)
                kept_rects.append((rx0, y0, rx1, y1))
                for seg in parts:
                    chunk_imgs.append(Image.fromarray(seg))
                    chunk_line_idx.append(lidx)

            if not chunk_imgs:
                continue

            # Dự đoán theo batch để tận dụng đa nhân CPU
            raw_texts, raw_probs = predictor.predict_batch(chunk_imgs, return_prob=True)
            texts = list(raw_texts)
            probs = [float(p) if p is not None and not np.isnan(p) else 0.9 for p in raw_probs]

            # Cơ chế lai: ở chế độ cân bằng (vgg_seq2seq), đọc lại riêng đoạn lặp chữ hoặc kém tin cậy bằng vgg_transformer
            if fallback_weights:
                suspect_ids = [
                    ci for ci, (t, p) in enumerate(zip(texts, probs))
                    if _has_repetition_loop(t or "") or p < FALLBACK_CONF_PROB
                ]
                if suspect_ids:
                    if fallback_predictor is None:
                        fallback_predictor = _load_predictor("vgg_transformer", fallback_weights)
                    fb_texts, fb_probs = fallback_predictor.predict_batch(
                        [chunk_imgs[ci] for ci in suspect_ids], return_prob=True
                    )
                    for ci, ft, fp in zip(suspect_ids, fb_texts, fb_probs):
                        fp_val = float(fp) if fp is not None and not np.isnan(fp) else 0.9
                        seq_loop = _has_repetition_loop(texts[ci] or "")
                        fb_loop = _has_repetition_loop(ft or "")
                        if (seq_loop and not fb_loop) or (not fb_loop and fp_val >= probs[ci] - 0.03):
                            texts[ci] = ft
                            probs[ci] = fp_val
                            fallback_chunks_used += 1

            # Ghép lại các đoạn chữ thuộc cùng một dòng theo đúng thứ tự trái -> phải
            line_parts: list[list[str]] = [[] for _ in kept_rects]
            line_probs: list[list[float]] = [[] for _ in kept_rects]
            for lidx, raw_text, p_val in zip(chunk_line_idx, texts, probs):
                part = unicodedata.normalize("NFC", (raw_text or "").strip())
                if part and _has_repetition_loop(part):
                    part = _trim_repetition_tail(part)
                if not part or not any(ch.isalnum() for ch in part):
                    continue
                line_parts[lidx].append(part)
                line_probs[lidx].append(p_val)

            page.insert_font(fontname="FOCR", fontfile=font_path)
            derot = page.derotation_matrix if page.rotation else None
            page_confs: list[float] = []
            low_boxes: list[list[float]] = []
            low_count = 0

            for (x0, y0, x1, y1), parts, lprobs in zip(kept_rects, line_parts, line_probs):
                if not parts:
                    continue
                text = " ".join(parts)
                r_pdf = fitz.Rect(x0 / scale, y0 / scale, x1 / scale, y1 / scale)
                fs = max(6.0, min(48.0, r_pdf.height * 0.78))
                tw = font_obj.text_length(text, fontsize=fs)
                sx = max(0.35, min(2.5, r_pdf.width / max(tw, 1.0)))
                pt = fitz.Point(r_pdf.x0, r_pdf.y1 - r_pdf.height * 0.18)

                if derot is None:
                    page.insert_text(
                        pt, text, fontname="FOCR", fontsize=fs, render_mode=3,
                        morph=(pt, fitz.Matrix(sx, 1.0)),
                    )
                else:
                    # Trang bị xoay: ánh xạ tọa độ hiển thị về tọa độ gốc chưa xoay
                    pt_u = pt * derot
                    page.insert_text(
                        pt_u, text, fontname="FOCR", fontsize=fs, render_mode=3,
                        rotate=page.rotation,
                    )
                total_lines += 1

                p_mean = float(np.mean(lprobs))
                p_min = float(np.min(lprobs))
                conf_pct = round(max(0.0, min(100.0, p_mean * 100.0)), 1)
                page_confs.append(conf_pct)
                if p_min < LOW_CONF_PROB:
                    low_count += 1
                    if len(low_boxes) < 300:
                        low_boxes.append([
                            round(x0 / W, 4), round(y0 / H, 4),
                            round(x1 / W, 4), round(y1 / H, 4),
                            round(max(0.0, min(100.0, p_min * 100.0)), 1),
                        ])

            if page_confs:
                confidence[pno + 1] = {
                    "mean": round(float(np.mean(page_confs)), 1),
                    "words": len(page_confs),
                    "low_words": low_count,
                    "boxes": low_boxes,
                }

        if total_lines:
            try:
                doc.subset_fonts()
            except Exception as e:  # noqa: BLE001
                log.warning("Không subset được font: %s", e)
            tmp_out = dst.with_suffix(".vietocr.tmp.pdf")
            doc.save(str(tmp_out), garbage=1, deflate=True)
            doc.close()
            shutil.move(str(tmp_out), str(dst))
        model_label = f"{resolved_model}+vgg_transformer" if fallback_chunks_used else resolved_model
        return VietOcrResult(warns, confidence, total_lines, model_label, fallback_chunks_used)
    finally:
        try:
            doc.close()
        except Exception:  # noqa: BLE001
            pass
