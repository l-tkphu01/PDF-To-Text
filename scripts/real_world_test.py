"""Kiểm thử thực tế: tải một PDF từ URL (SSRF-safe), chạy qua toàn bộ pipeline qua API và in báo cáo.

Dùng: python scripts/real_world_test.py <url> [--mode high]
Cần backend và các công cụ OCR sẵn có (khuyến nghị chạy trong container).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
tmp = tempfile.mkdtemp(prefix="docextract_rw_")
os.environ.setdefault("STORAGE_DIR", tmp)

import fitz  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import create_app  # noqa: E402

DEFAULT_URL = "https://datafiles.chinhphu.vn/cpp/files/vbpq/2026/3/87-vbhn-vpqh.pdf"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?", default=DEFAULT_URL)
    ap.add_argument("--mode", default="auto", choices=["auto", "fast", "balanced", "high"])
    args = ap.parse_args()
    with TestClient(create_app(get_settings())) as c:
        r = c.post("/api/files/url", json={"url": args.url})
        if r.status_code != 200:
            print("Không tải được:", r.text)
            return 2
        f = r.json()["file"]
        print(json.dumps({k: f[k] for k in ("filename", "pages", "doc_type", "text_layer", "recommended_method", "sha256")}, ensure_ascii=False, indent=1))
        job = c.post("/api/jobs", json={"file_ids": [f["id"]], "mode": args.mode}).json()
        t0 = time.time()
        while True:
            j = c.get(f"/api/jobs/{job['id']}").json()
            it = j["items"][0]
            print(f"[{time.time() - t0:6.1f}s] {it['status']}: {it['message']}")
            if j["done"]:
                break
            time.sleep(2)
        if it["error"]:
            print("LỖI:", it["error"])
            return 1
        out = c.get(f"/api/jobs/{job['id']}/items/{it['id']}/result").content
        orig = c.get(f"/api/files/{f['id']}/original").content
        print("Giữ nguyên byte (không OCR):", out == orig)
        doc = fitz.open("pdf", out)
        text = "".join(doc[i].get_text() for i in range(min(3, doc.page_count)))
        print(f"Trang: {doc.page_count}; ký tự trích xuất 3 trang đầu: {len(text)}")
        for chk in (it["result"]["report"] or {}).get("checks", []):
            print(f"  [{chk['status']:4}] {chk['name']}: {chk['detail']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
