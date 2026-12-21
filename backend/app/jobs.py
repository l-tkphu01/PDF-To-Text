"""Quản lý tài liệu đã tải lên và các tác vụ chuyển đổi (hàng loạt, lỗi một tệp không ảnh hưởng tệp khác)."""
from __future__ import annotations

import logging
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fitz

from .config import Settings, get_settings
from .services import file_manager as fm
from .services import image_converter, tiff_converter, word_converter
from .services.document_detector import Detection, UnsupportedFormat, detect
from .services.ocr_engine import OcrUnavailable
from .services.pdf_analyzer import InvalidPdf, ProtectedDocument, analyze_pdf
from .services.runner import IsolatedError, run_isolated

log = logging.getLogger(__name__)

TERMINAL = {"completed", "needs_review", "failed"}
DOC_TYPE_LABEL = {"text": "PDF có văn bản", "scan": "PDF scan (chỉ có ảnh)", "mixed": "PDF hỗn hợp", "blank": "PDF trống"}
TEXT_LAYER_LABEL = {"full": "Đầy đủ", "partial": "Một phần / có lỗi", "none": "Không có"}


class DocumentError(Exception):
    pass


class Store:
    def __init__(self, settings: Settings | None = None):
        self.s = settings or get_settings()
        self.docs: dict[str, dict] = {}
        self.jobs: dict[str, dict] = {}
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=self.s.max_workers, thread_name_prefix="convert")
        self._load_docs()

    # ---------- tài liệu ----------
    def _load_docs(self):
        for d in self.s.originals_dir.iterdir():
            if d.is_dir() and fm.ID_RE.match(d.name):
                meta = fm.read_meta(d)
                if meta:
                    self.docs[d.name] = meta

    def ingest(self, tmp_path: Path, filename: str, size: int, sha: str) -> dict:
        """Kiểm tra định dạng thực tế, lưu bản gốc (không bao giờ ghi đè), phân tích."""
        filename = fm.sanitize_filename(filename)
        try:
            det: Detection = detect(tmp_path, filename)
        except UnsupportedFormat as e:
            tmp_path.unlink(missing_ok=True)
            raise DocumentError(str(e)) from e
        doc_id = fm.new_id()
        d = fm.doc_dir(self.s.originals_dir, doc_id)
        d.mkdir(parents=True, exist_ok=False)
        stored = d / f"original{det.ext}"
        tmp_path.replace(stored)
        try:
            meta = self._analyze(doc_id, stored, filename, det, size, sha)
        except (InvalidPdf, ProtectedDocument, Exception) as e:  # noqa: BLE001
            import shutil
            shutil.rmtree(d, ignore_errors=True)
            if isinstance(e, (InvalidPdf, ProtectedDocument)):
                raise DocumentError(str(e)) from e
            log.exception("Phân tích thất bại")
            raise DocumentError(f"Tệp hỏng hoặc không đọc được: {e}") from e
        fm.write_meta(d, meta)
        with self.lock:
            self.docs[doc_id] = meta
        return meta

    def _analyze(self, doc_id: str, path: Path, filename: str, det: Detection, size: int, sha: str) -> dict:
        warnings = list(det.warnings)
        meta = {
            "id": doc_id, "filename": filename, "kind": det.kind, "format": det.format, "size": size,
            "sha256": sha, "path": str(path), "pages": None, "doc_type": "", "text_layer": "Không áp dụng",
            "recommended_method": "", "has_digital_signature": det.has_digital_signature, "warnings": warnings,
            "created": time.time(), "previewable": det.kind in ("pdf", "image"),
        }
        if det.kind == "pdf":
            a = analyze_pdf(path)
            if a.page_count > self.s.max_pages:
                raise DocumentError(f"PDF có {a.page_count} trang, vượt giới hạn {self.s.max_pages}.")
            meta.update(
                pages=a.page_count, doc_type=DOC_TYPE_LABEL[a.doc_type],
                text_layer=TEXT_LAYER_LABEL[a.text_layer_status], recommended_method=a.recommended_method,
                has_digital_signature=a.has_digital_signature, analysis=a.to_dict(),
            )
            if a.has_digital_signature:
                warnings.append("PDF có chữ ký số. Nếu cần OCR, bản chuyển đổi sẽ làm mất hiệu lực xác thực chữ ký.")
            if a.is_encrypted:
                warnings.append("PDF có mã hóa (không yêu cầu mật khẩu mở). Một số thao tác có thể bị hạn chế.")
        elif det.kind == "image":
            info = image_converter.image_info(path)
            meta.update(pages=1, doc_type="Ảnh (cần OCR)", recommended_method="Ảnh → PDF (img2pdf, không nén lại) + OCR",
                        info=info)
            if max(info["width"], info["height"]) < 1000:
                warnings.append("Ảnh có độ phân giải thấp; độ chính xác OCR có thể giảm. Nên dùng chế độ Chính xác cao.")
        elif det.kind == "tiff":
            n = tiff_converter.count_frames(path)
            meta.update(pages=n, doc_type=f"TIFF {n} trang (cần OCR)",
                        recommended_method="TIFF → PDF (đủ mọi trang) + OCR")
        else:
            pages = word_converter.docx_expected_pages(path) if det.kind == "docx" else None
            meta.update(pages=pages, doc_type="Tài liệu Word",
                        recommended_method="Word → PDF bằng LibreOffice; OCR chỉ với hình ảnh có chữ")
            meta["text_layer"] = "Sẽ có sau khi chuyển đổi"
            warnings.append("Word được chuyển bằng LibreOffice: bố cục có thể khác Microsoft Word nếu thiếu font.")
        return meta

    def public_doc(self, meta: dict) -> dict:
        return {k: v for k, v in meta.items() if k not in ("path", "analysis")}

    def get_doc(self, doc_id: str) -> dict:
        fm.check_id(doc_id)
        with self.lock:
            m = self.docs.get(doc_id)
        if not m:
            raise KeyError(doc_id)
        return m

    def delete_doc(self, doc_id: str):
        m = self.get_doc(doc_id)
        import shutil
        shutil.rmtree(Path(m["path"]).parent, ignore_errors=True)
        with self.lock:
            self.docs.pop(doc_id, None)

    # ---------- tác vụ ----------
    def create_job(self, file_ids: list[str], opts: dict) -> dict:
        metas = [self.get_doc(i) for i in file_ids]
        if not metas:
            raise DocumentError("Chưa chọn tài liệu nào.")
        groups: list[list[dict]] = []
        mergeable = [m for m in metas if m["kind"] in ("image", "tiff")]
        if opts.get("merge_images") and len(mergeable) >= 2:
            placed = False
            for m in metas:
                if m["kind"] in ("image", "tiff"):
                    if not placed:
                        groups.append(mergeable)
                        placed = True
                else:
                    groups.append([m])
        else:
            groups = [[m] for m in metas]
        job_id = fm.new_id()
        items = []
        used_names: dict[str, int] = {}
        for g in groups:
            name = "tai-lieu-gop" if len(g) > 1 else Path(g[0]["filename"]).stem
            n = used_names.get(name, 0)
            used_names[name] = n + 1
            out_name = f"{name}.pdf" if n == 0 else f"{name}_{n + 1}.pdf"
            items.append({
                "id": fm.new_id(), "name": out_name, "file_ids": [m["id"] for m in g],
                "filenames": [m["filename"] for m in g], "kind": "merged" if len(g) > 1 else g[0]["kind"],
                "status": "queued", "stage": "queued", "message": "Đang chờ xử lý", "result": None,
                "error": None, "started": None, "finished": None, "has_source_preview": False,
            })
        job = {"id": job_id, "created": time.time(), "options": opts, "items": items}
        (self.s.converted_dir / job_id).mkdir(parents=True, exist_ok=True)
        with self.lock:
            self.jobs[job_id] = job
        for it in items:
            self.pool.submit(self._run_item, job_id, it)
        return job

    def _set(self, item: dict, **kw):
        with self.lock:
            item.update(kw)

    def _run_item(self, job_id: str, item: dict):
        job = self.jobs[job_id]
        o = job["options"]
        self._set(item, status="analyzing", stage="analyzing", message="Đang phân tích", started=time.time())
        out_dir = self.s.converted_dir / job_id
        output = out_dir / f"{item['id']}.pdf"
        try:
            metas = [self.get_doc(i) for i in item["file_ids"]]
            spec = {
                "inputs": [{"path": m["path"], "kind": m["kind"], "filename": m["filename"], "sha256": m["sha256"]}
                           for m in metas],
                "options": {"lang": o["lang"], "mode": o["mode"], "engine": o.get("engine", "auto"),
                            "preserve": o["preserve"], "validate": o["validate_quality"]},
                "workdir": str(self.s.temp_dir / item["id"]),
                "output": str(output),
                "preview_output": str(out_dir / f"{item['id']}.source.pdf"),
                "acknowledge_signature": o.get("acknowledge_signature", False),
                "signed": any(m.get("has_digital_signature") for m in metas),
                "settings": {
                    "default_dpi": self.s.default_dpi, "soffice_path": self.s.soffice_path,
                    "soffice_timeout": self.s.soffice_timeout_s, "tessdata_fast": self.s.tessdata_fast,
                    "tessdata_best": self.s.tessdata_best, "vietocr_weights_dir": self.s.vietocr_weights_dir,
                    "ocr_jobs": self.s.ocr_jobs, "max_pages": self.s.max_pages,
                },
            }

            def on_progress(stage: str, msg: str):
                self._set(item, status=stage, stage=stage, message=msg)

            result = run_isolated(spec, on_progress, self.s.job_timeout_s, self.s.max_memory_mb)
            status = result["status"]
            self._set(item, status=status, stage=status, result=result, finished=time.time(),
                      has_source_preview=bool(result.get("preview_pdf")),
                      message={"completed": "Hoàn thành", "needs_review": "Cần kiểm tra lại", "failed": "Kiểm tra chất lượng thất bại"}[status])
            if status == "failed":
                self._set(item, error="PDF đầu ra không đạt kiểm tra chất lượng. Xem báo cáo chi tiết.")
        except (IsolatedError, OcrUnavailable, DocumentError, KeyError) as e:
            log.warning("Mục %s thất bại: %s", item["name"], e)
            self._set(item, status="failed", stage="failed", error=str(e), message="Thất bại", finished=time.time())
        except Exception as e:  # noqa: BLE001
            log.exception("Lỗi không mong đợi")
            self._set(item, status="failed", stage="failed", error=f"Lỗi nội bộ: {e}", message="Thất bại", finished=time.time())

    def get_job(self, job_id: str) -> dict:
        fm.check_id(job_id)
        with self.lock:
            j = self.jobs.get(job_id)
        if not j:
            raise KeyError(job_id)
        return j

    def public_job(self, job: dict) -> dict:
        with self.lock:
            items = [dict(i) for i in job["items"]]
        done = all(i["status"] in TERMINAL for i in items)
        return {"id": job["id"], "created": job["created"], "options": job["options"], "items": items, "done": done}

    def get_item(self, job_id: str, item_id: str) -> dict:
        fm.check_id(item_id)
        for it in self.get_job(job_id)["items"]:
            if it["id"] == item_id:
                return it
        raise KeyError(item_id)

    def build_zip(self, job_id: str) -> Path:
        job = self.get_job(job_id)
        z = self.s.temp_dir / f"{fm.new_id()}.zip"
        used: set[str] = set()
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for it in job["items"]:
                if it["status"] in ("completed", "needs_review") and it["result"]:
                    p = Path(it["result"]["output"])
                    if p.exists():
                        name = fm.sanitize_filename(it["name"])
                        base, i = name, 1
                        while name in used:
                            i += 1
                            name = f"{Path(base).stem}_{i}.pdf"
                        used.add(name)
                        zf.write(p, name)
        return z

    def cleanup_loop(self):
        while True:
            try:
                n = fm.cleanup_old(self.s.originals_dir, self.s.retention_hours)
                n += fm.cleanup_old(self.s.converted_dir, self.s.retention_hours)
                n += fm.cleanup_old(self.s.temp_dir, 2)
                if n:
                    log.info("Đã dọn %s mục lưu trữ cũ", n)
                cutoff = time.time() - self.s.retention_hours * 3600
                with self.lock:
                    for k in [k for k, v in self.docs.items() if v["created"] < cutoff]:
                        self.docs.pop(k, None)
                    for k in [k for k, v in self.jobs.items() if v["created"] < cutoff]:
                        self.jobs.pop(k, None)
            except Exception:  # noqa: BLE001
                log.exception("Lỗi dọn dẹp")
            time.sleep(1800)
