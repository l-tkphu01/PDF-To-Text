"""REST API của DocExtract."""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..jobs import DocumentError, Store
from ..services import file_manager as fm
from ..services import url_fetcher
from ..services.ocr_engine import tesseract_info
from ..services.vietocr_engine import vietocr_info
from ..services.word_converter import find_soffice

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

MEDIA = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "doc": "application/msword", "tiff": "image/tiff"}


def store(request: Request) -> Store:
    return request.app.state.store


class UrlRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class JobRequest(BaseModel):
    file_ids: list[str] = Field(min_length=1, max_length=500)
    lang: Literal["vie", "eng", "vie+eng"] = "vie+eng"
    mode: Literal["auto", "fast", "balanced", "high"] = "auto"
    engine: Literal["auto", "vietocr", "tesseract"] = "auto"
    preserve: bool = True
    validate_quality: bool = True
    merge_images: bool = False
    acknowledge_signature: bool = False


@router.get("/health")
def health(request: Request):
    s = store(request).s
    tess = ""
    for d in (s.tessdata_best, s.tessdata_fast):
        if d:
            tess = d
            break
    info = tesseract_info(tess)
    best = bool(s.tessdata_best) and (Path(s.tessdata_best) / "vie.traineddata").exists()
    fast = bool(s.tessdata_fast) and (Path(s.tessdata_fast) / "vie.traineddata").exists()
    return {
        "status": "ok",
        "tesseract": info,
        "tessdata_best": best,
        "tessdata_fast": fast,
        "vietocr": vietocr_info(s.vietocr_weights_dir),
        "libreoffice": bool(find_soffice(s.soffice_path)),
        "max_upload_mb": s.max_upload_mb,
        "formats": [".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png", ".tif", ".tiff"],
    }


@router.post("/files")
def upload_files(request: Request, files: list[UploadFile] = File(...)):
    st = store(request)
    results = []
    for up in files:
        name = fm.sanitize_filename(up.filename or "document")
        tmp = st.s.temp_dir / f"{fm.new_id()}.upload"
        try:
            size, sha = fm.stream_to_file(up.file, tmp, st.s.max_upload_bytes)
            meta = st.ingest(tmp, name, size, sha)
            results.append({"ok": True, "file": st.public_doc(meta)})
        except fm.FileTooLarge as e:
            results.append({"ok": False, "filename": name, "error": str(e)})
        except DocumentError as e:
            results.append({"ok": False, "filename": name, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            log.exception("Tải lên thất bại")
            results.append({"ok": False, "filename": name, "error": f"Lỗi xử lý tệp: {e}"})
        finally:
            tmp.unlink(missing_ok=True)
    return {"results": results}


@router.post("/files/url")
def upload_from_url(request: Request, body: UrlRequest):
    st = store(request)
    tmp = st.s.temp_dir / f"{fm.new_id()}.upload"
    try:
        name = url_fetcher.fetch_url(
            body.url, tmp, st.s.max_upload_bytes, st.s.url_timeout_s, st.s.max_redirects, st.s.allow_private_urls
        )
        size = tmp.stat().st_size
        sha = fm.sha256_file(tmp)
        meta = st.ingest(tmp, name, size, sha)
        return {"ok": True, "file": st.public_doc(meta)}
    except (url_fetcher.UnsafeUrl, url_fetcher.FetchError, fm.FileTooLarge, DocumentError) as e:
        raise HTTPException(400, str(e))
    finally:
        tmp.unlink(missing_ok=True)


def _doc_or_404(st: Store, doc_id: str) -> dict:
    try:
        return st.get_doc(doc_id)
    except (KeyError, fm.InvalidId):
        raise HTTPException(404, "Không tìm thấy tài liệu.")


@router.get("/files/{doc_id}")
def get_file(request: Request, doc_id: str):
    st = store(request)
    return st.public_doc(_doc_or_404(st, doc_id))


@router.delete("/files/{doc_id}")
def delete_file(request: Request, doc_id: str):
    st = store(request)
    _doc_or_404(st, doc_id)
    st.delete_doc(doc_id)
    return {"ok": True}


@router.get("/files/{doc_id}/original")
def download_original(request: Request, doc_id: str, download: bool = False):
    st = store(request)
    m = _doc_or_404(st, doc_id)
    media = MEDIA.get(m["kind"]) or ("image/png" if m["format"] == "PNG" else "image/jpeg")
    return FileResponse(m["path"], media_type=media, filename=m["filename"] if download else None,
                        content_disposition_type="attachment" if download else "inline")


def _job_or_404(st: Store, job_id: str):
    try:
        return st.get_job(job_id)
    except (KeyError, fm.InvalidId):
        raise HTTPException(404, "Không tìm thấy tác vụ.")


def _item_or_404(st: Store, job_id: str, item_id: str) -> dict:
    _job_or_404(st, job_id)
    try:
        return st.get_item(job_id, item_id)
    except (KeyError, fm.InvalidId):
        raise HTTPException(404, "Không tìm thấy mục.")


@router.post("/jobs")
def create_job(request: Request, body: JobRequest):
    st = store(request)
    try:
        job = st.create_job(body.file_ids, body.model_dump(exclude={"file_ids"}))
    except KeyError:
        raise HTTPException(404, "Một hoặc nhiều tài liệu không còn tồn tại; hãy tải lên lại.")
    except (DocumentError, fm.InvalidId) as e:
        raise HTTPException(400, str(e))
    return st.public_job(job)


@router.get("/jobs/{job_id}")
def get_job(request: Request, job_id: str):
    st = store(request)
    return st.public_job(_job_or_404(st, job_id))


@router.get("/jobs/{job_id}/items/{item_id}/result")
def result_pdf(request: Request, job_id: str, item_id: str, download: bool = False):
    st = store(request)
    it = _item_or_404(st, job_id, item_id)
    if not it.get("result"):
        raise HTTPException(409, "Chưa có kết quả.")
    return FileResponse(it["result"]["output"], media_type="application/pdf",
                        filename=it["name"] if download else None,
                        content_disposition_type="attachment" if download else "inline")


@router.get("/jobs/{job_id}/items/{item_id}/source")
def source_pdf(request: Request, job_id: str, item_id: str):
    """PDF bản gốc trước OCR (dùng cho cột trái khi đầu vào là ảnh/TIFF)."""
    st = store(request)
    it = _item_or_404(st, job_id, item_id)
    p = (it.get("result") or {}).get("preview_pdf")
    if not p or not Path(p).exists():
        raise HTTPException(404, "Không có bản xem trước.")
    return FileResponse(p, media_type="application/pdf", content_disposition_type="inline")


@router.get("/jobs/{job_id}/zip")
def zip_results(request: Request, job_id: str, bg: BackgroundTasks):
    st = store(request)
    _job_or_404(st, job_id)
    z = st.build_zip(job_id)
    bg.add_task(lambda: z.unlink(missing_ok=True))
    return FileResponse(z, media_type="application/zip", filename="docextract-ket-qua.zip")
