"""Chuyển DOC/DOCX sang PDF bằng LibreOffice Headless (không dùng python-docx)."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import fitz

log = logging.getLogger(__name__)

# Font phổ biến của Word -> font mã nguồn mở tương thích số đo (không đổi ngắt dòng/trang)
METRIC_COMPATIBLE = {
    "times new roman": "liberation serif",
    "arial": "liberation sans",
    "courier new": "liberation mono",
    "calibri": "carlito",
    "cambria": "caladea",
    "arial narrow": "liberation sans narrow",
}
IGNORED_FONTS = {"", "symbol", "wingdings", "wingdings 2", "wingdings 3", "webdings", "mt extra"}

_XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="ShowTipOfTheDay" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""

PDF_FILTER = (
    'pdf:writer_pdf_Export:{"UseLosslessCompression":{"type":"boolean","value":"true"},'
    '"ReduceImageResolution":{"type":"boolean","value":"false"},'
    '"ExportBookmarks":{"type":"boolean","value":"true"},'
    '"ExportNotes":{"type":"boolean","value":"false"}}'
)


class WordConversionError(Exception):
    pass


def find_soffice(configured: str = "") -> str | None:
    if configured and Path(configured).exists():
        return configured
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
            c = Path(base) / "LibreOffice" / "program" / "soffice.exe"
            if base and c.exists():
                return str(c)
    return None


def installed_font_families() -> set[str] | None:
    """Trả về tập họ font cài trên máy (chữ thường) hoặc None nếu không xác định được."""
    fc = shutil.which("fc-list")
    if fc:
        try:
            out = subprocess.run([fc, ":", "family"], capture_output=True, text=True, timeout=30).stdout
            fams: set[str] = set()
            for line in out.splitlines():
                for fam in line.split(","):
                    fams.add(fam.strip().lower())
            return fams
        except Exception:  # noqa: BLE001
            return None
    if sys.platform.startswith("win"):
        d = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        if d.exists():
            return {p.stem.lower() for p in d.iterdir()} | {"arial", "times new roman", "calibri", "cambria", "courier new"}
    return None


def _docx_read_member(z: zipfile.ZipFile, canonical: str) -> bytes | None:
    target = canonical.replace("\\", "/")
    for name in z.namelist():
        if name.replace("\\", "/") == target:
            return z.read(name)
    return None


def _normalize_docx_zip_slashes(src: Path, dst: Path) -> None:
    """Chuyển đường dẫn dấu '\\' trong ZIP .docx (thường gặp ở file ký số Windows) sang '/' ở bản tạm cho LibreOffice Linux."""
    try:
        with zipfile.ZipFile(src, "r") as zin:
            if not any("\\" in info.filename for info in zin.infolist()):
                shutil.copyfile(src, dst)
                return
            with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                for info in zin.infolist():
                    new_name = info.filename.replace("\\", "/")
                    zout.writestr(new_name, zin.read(info.filename))
    except Exception:  # noqa: BLE001
        shutil.copyfile(src, dst)


def docx_declared_fonts(path: Path) -> set[str]:
    fonts: set[str] = set()
    try:
        with zipfile.ZipFile(path) as z:
            for name in ("word/fontTable.xml", "word/document.xml", "word/styles.xml"):
                raw = _docx_read_member(z, name)
                if raw is not None:
                    xml = raw.decode("utf8", "ignore")
                    fonts.update(m.lower() for m in re.findall(r'w:(?:ascii|hAnsi|eastAsia|cs)="([^"]+)"', xml))
                    if name == "word/fontTable.xml":
                        fonts.update(m.lower() for m in re.findall(r'<w:font w:name="([^"]+)"', xml))
    except Exception:  # noqa: BLE001
        pass
    return {f for f in fonts if f not in IGNORED_FONTS}


def docx_expected_pages(path: Path) -> int | None:
    try:
        with zipfile.ZipFile(path) as z:
            raw = _docx_read_member(z, "docProps/app.xml")
            if raw is None:
                return None
            xml = raw.decode("utf8", "ignore")
        m = re.search(r"<Pages>(\d+)</Pages>", xml)
        return int(m.group(1)) if m else None
    except Exception:  # noqa: BLE001
        return None


def check_fonts(path: Path, ext: str) -> list[str]:
    warnings: list[str] = []
    if ext != ".docx":
        warnings.append("Tệp .doc cũ: không thể đối chiếu danh sách font; hãy kiểm tra bố cục PDF so với bản gốc.")
        return warnings
    declared = docx_declared_fonts(path)
    installed = installed_font_families()
    if installed is None:
        warnings.append("Không xác định được danh sách font trên máy xử lý; bố cục có thể khác bản gốc.")
        return warnings
    missing, substituted = [], []
    for f in sorted(declared):
        if f in installed:
            continue
        sub = METRIC_COMPATIBLE.get(f)
        if sub and sub in installed:
            substituted.append(f"{f} → {sub}")
        else:
            missing.append(f)
    if missing:
        warnings.append("Thiếu font: " + ", ".join(missing) + ". LibreOffice dùng font thay thế nên bố cục có thể khác bản gốc.")
    if substituted:
        warnings.append("Font được thay bằng font tương thích số đo: " + "; ".join(substituted) + ".")
    return warnings


def convert_word_to_pdf(src: Path, ext: str, out_pdf: Path, workdir: Path, soffice: str = "", timeout: int = 300) -> list[str]:
    """Chuyển Word sang PDF. Trả về danh sách cảnh báo (font, số trang...)."""
    exe = find_soffice(soffice)
    if not exe:
        raise WordConversionError("Không tìm thấy LibreOffice (soffice). Cài LibreOffice hoặc dùng Docker.")
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    indir = Path(tempfile.mkdtemp(prefix="in_", dir=workdir))
    outdir = Path(tempfile.mkdtemp(prefix="out_", dir=workdir))
    profile = Path(tempfile.mkdtemp(prefix="lo_profile_", dir=workdir))
    (profile / "user").mkdir()
    (profile / "user" / "registrymodifications.xcu").write_text(_XCU, encoding="utf8")
    local = indir / f"input{ext}"
    if ext == ".docx":
        _normalize_docx_zip_slashes(src, local)
    else:
        shutil.copyfile(src, local)  # tên cố định, an toàn; không đụng tệp gốc
    cmd = [
        exe, "--headless", "--invisible", "--norestore", "--nologo", "--nodefault", "--nolockcheck",
        f"-env:UserInstallation={profile.as_uri()}",
        "--convert-to", PDF_FILTER, "--outdir", str(outdir), str(local),
    ]
    env = dict(os.environ, HOME=str(profile), SAL_USE_VCLPLUGIN="svp")
    log.info("LibreOffice: %s", " ".join(cmd[:3]))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=str(workdir))
    except subprocess.TimeoutExpired as e:
        raise WordConversionError(f"LibreOffice vượt quá thời gian cho phép ({timeout}s).") from e
    produced = outdir / "input.pdf"
    if not produced.exists() or produced.stat().st_size == 0:
        raise WordConversionError(f"LibreOffice không tạo được PDF. {proc.stderr.strip()[:300]}")
    shutil.move(str(produced), out_pdf)

    warnings = check_fonts(src, ext)
    expected = docx_expected_pages(src) if ext == ".docx" else None
    if expected:
        with fitz.open(str(out_pdf)) as d:
            if d.page_count != expected:
                warnings.append(
                    f"Số trang PDF ({d.page_count}) khác số trang Word khai báo ({expected}). "
                    "Bố cục có thể khác bản gốc, hãy đối chiếu."
                )
    for d in (indir, outdir, profile):
        shutil.rmtree(d, ignore_errors=True)
    return warnings
