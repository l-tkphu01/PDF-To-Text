import io
import time

import fitz
import pytest
from fastapi.testclient import TestClient

from .conftest import (HAS_SOFFICE, make_docx, make_mixed_pdf, make_scan_pdf, make_text_pdf, needs_ocr,
                       needs_soffice, tess_has_vie, text_image)


@pytest.fixture
def client(storage_env):
    from app.config import get_settings
    from app.main import create_app

    app = create_app(get_settings())
    with TestClient(app) as c:
        yield c


def wait_job(client, job_id, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["done"]:
            return j
        time.sleep(0.5)
    raise AssertionError("Job quá thời gian")


def upload(client, name, data):
    r = client.post("/api/files", files=[("files", (name, data))])
    assert r.status_code == 200
    return r.json()["results"][0]


def test_health(client):
    r = client.get("/api/health").json()
    assert r["status"] == "ok" and ".tiff" in r["formats"]


def test_upload_info_and_rejections(client, tmp_path):
    p = make_text_pdf(tmp_path / "t.pdf", pages=3)
    res = upload(client, "văn bản.pdf", p.read_bytes())
    assert res["ok"]
    f = res["file"]
    assert f["pages"] == 3 and f["text_layer"] == "Đầy đủ" and f["format"] == "PDF" and len(f["sha256"]) == 64
    # tệp giả mạo, sai định dạng, quá lớn
    assert not upload(client, "x.pdf", b"hello world")["ok"]
    assert not upload(client, "x.exe", b"MZ....")["ok"]
    r = client.post("/api/files", files=[("files", ("big.pdf", b"%PDF-" + b"0" * (21 * 1024 * 1024)))])
    assert "giới hạn" in r.json()["results"][0]["error"]


def test_original_never_modified_and_download(client, tmp_path):
    data = make_text_pdf(tmp_path / "t.pdf").read_bytes()
    f = upload(client, "../../evil.pdf", data)["file"]
    assert f["filename"] == "evil.pdf"
    assert client.get(f"/api/files/{f['id']}/original").content == data
    assert client.get("/api/files/..%2F..%2Fetc/original").status_code in (404, 422)
    assert client.get("/api/files/" + "0" * 32).status_code == 404


def test_text_pdf_job_keeps_original_and_zip(client, tmp_path):
    data = make_text_pdf(tmp_path / "t.pdf").read_bytes()
    f = upload(client, "a.pdf", data)["file"]
    job = client.post("/api/jobs", json={"file_ids": [f["id"]]}).json()
    j = wait_job(client, job["id"])
    it = j["items"][0]
    assert it["status"] == "completed", it
    assert it["result"]["ocr_applied"] is False
    out = client.get(f"/api/jobs/{job['id']}/items/{it['id']}/result").content
    assert out == data  # giữ nguyên PDF đã có văn bản
    assert all(i["unchanged"] for i in it["result"]["integrity"])
    z = client.get(f"/api/jobs/{job['id']}/zip")
    assert z.status_code == 200 and z.content[:2] == b"PK"


def test_batch_isolation_one_failure_does_not_block_others(client, tmp_path):
    good = upload(client, "ok.pdf", make_text_pdf(tmp_path / "t.pdf").read_bytes())["file"]
    docx = upload(client, "w.docx", make_docx(tmp_path / "w.docx").read_bytes())["file"]
    job = client.post("/api/jobs", json={"file_ids": [docx["id"], good["id"]]}).json()
    j = wait_job(client, job["id"])
    by = {i["filenames"][0]: i for i in j["items"]}
    assert by["ok.pdf"]["status"] == "completed"
    if not HAS_SOFFICE:  # không có LibreOffice -> mục Word lỗi rõ ràng, mục PDF không bị ảnh hưởng
        assert by["w.docx"]["status"] == "failed" and "LibreOffice" in by["w.docx"]["error"]


@needs_ocr
def test_image_batch_merge_ordered(client, tmp_path):
    ids = []
    for name, line in [("b.png", "Trang thứ hai"), ("a.png", "Trang thứ nhất")]:
        buf = io.BytesIO()
        text_image(lines=[line, "Cộng hòa xã hội chủ nghĩa Việt Nam"]).save(buf, "PNG")
        ids.append(upload(client, name, buf.getvalue())["file"]["id"])
    job = client.post("/api/jobs", json={"file_ids": ids, "merge_images": True, "mode": "balanced"}).json()
    assert len(job["items"]) == 1
    j = wait_job(client, job["id"])
    it = j["items"][0]
    assert it["status"] in ("completed", "needs_review"), it
    pdf = client.get(f"/api/jobs/{job['id']}/items/{it['id']}/result").content
    with fitz.open("pdf", pdf) as d:
        assert d.page_count == 2
        assert "hai" in d[0].get_text() and "nhất" in d[1].get_text()
    assert client.get(f"/api/jobs/{job['id']}/items/{it['id']}/source").status_code == 200


@needs_ocr
def test_scan_pdf_job_is_searchable(client, tmp_path):
    f = upload(client, "scan.pdf", make_scan_pdf(tmp_path / "s.pdf").read_bytes())["file"]
    assert f["doc_type"].startswith("PDF scan")
    job = client.post("/api/jobs", json={"file_ids": [f["id"]], "mode": "high"}).json()
    it = wait_job(client, job["id"])["items"][0]
    assert it["status"] in ("completed", "needs_review"), it
    pdf = client.get(f"/api/jobs/{job['id']}/items/{it['id']}/result").content
    with fitz.open("pdf", pdf) as d:
        assert d[0].search_for("Hạnh phúc")


@needs_soffice
def test_word_to_pdf_job(client, tmp_path):
    f = upload(client, "w.docx", make_docx(tmp_path / "w.docx").read_bytes())["file"]
    it = wait_job(client, client.post("/api/jobs", json={"file_ids": [f["id"]]}).json()["id"])["items"][0]
    assert it["status"] in ("completed", "needs_review"), it
    assert it["result"]["ocr_applied"] is False


def test_signed_confirmation_required(client, tmp_path):
    """PDF scan có chữ ký số phải được xác nhận trước khi xử lý (tiến trình không sửa tài liệu nếu chưa xác nhận)."""
    from app.services import pipeline

    spec = {"inputs": [{"path": str(make_scan_pdf(tmp_path / "s.pdf")), "kind": "pdf", "filename": "s.pdf", "sha256": ""}],
            "options": {"lang": "vie+eng", "mode": "fast", "preserve": True, "validate": False},
            "workdir": str(tmp_path / "w"), "output": str(tmp_path / "o.pdf"), "signed": True,
            "acknowledge_signature": False,
            "settings": {"default_dpi": 300, "soffice_path": "", "soffice_timeout": 10, "tessdata_fast": "", "tessdata_best": "",
                         "ocr_jobs": 1, "max_pages": 100}}
    with pytest.raises(pipeline.ConversionFailed, match="chữ ký số"):
        pipeline.process_item(spec, lambda s, m: None)
