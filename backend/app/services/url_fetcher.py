"""Tải tài liệu từ URL, chống SSRF: kiểm tra địa chỉ IP sau DNS và sau MỖI lần chuyển hướng,
kết nối thẳng tới IP đã kiểm tra (chống DNS rebinding)."""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from .file_manager import FileTooLarge, sanitize_filename

ALLOWED_PORTS = {80, 443, 8080, 8443}
USER_AGENT = "DocExtract/1.0"


class UnsafeUrl(Exception):
    pass


class FetchError(Exception):
    pass


def _is_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return a.is_global and not (a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local or a.is_private)


def resolve_public(host: str, port: int, allow_private: bool = False) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise UnsafeUrl(f"Không phân giải được tên miền: {host}") from e
    ips = list(dict.fromkeys(i[4][0] for i in infos))
    if not ips:
        raise UnsafeUrl("Không có địa chỉ IP.")
    if not allow_private:
        for ip in ips:
            if not _is_public(ip):
                raise UnsafeUrl("URL trỏ tới địa chỉ nội bộ/không công khai nên bị chặn (chống SSRF).")
    return ips


def validate_url(url: str, allow_private: bool = False) -> tuple[str, str, int, list[str]]:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrl("Chỉ chấp nhận URL http/https.")
    if not parts.hostname:
        raise UnsafeUrl("URL không hợp lệ.")
    if parts.username or parts.password:
        raise UnsafeUrl("URL chứa thông tin đăng nhập không được hỗ trợ.")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if not allow_private and port not in ALLOWED_PORTS:
        raise UnsafeUrl(f"Cổng {port} không được phép.")
    ips = resolve_public(parts.hostname, port, allow_private)
    return parts.scheme, parts.hostname, port, ips


class _Conn:
    @staticmethod
    def make(scheme: str, host: str, port: int, ip: str, timeout: int):
        if scheme == "https":
            ctx = ssl.create_default_context()

            class C(http.client.HTTPSConnection):
                def connect(self_inner):
                    sock = socket.create_connection((ip, port), timeout)
                    self_inner.sock = ctx.wrap_socket(sock, server_hostname=host)

            return C(host, port, timeout=timeout, context=ctx)

        class H(http.client.HTTPConnection):
            def connect(self_inner):
                self_inner.sock = socket.create_connection((ip, port), timeout)

        return H(host, port, timeout=timeout)


def fetch_url(url: str, dst: Path, max_bytes: int, timeout: int = 60, max_redirects: int = 5,
              allow_private: bool = False) -> str:
    """Tải URL vào dst. Trả về tên tệp gợi ý."""
    current = url
    for _ in range(max_redirects + 1):
        scheme, host, port, ips = validate_url(current, allow_private)
        parts = urlsplit(current)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        conn = _Conn.make(scheme, host, port, ips[0], timeout)
        try:
            conn.request("GET", path, headers={"Host": parts.netloc, "User-Agent": USER_AGENT, "Accept": "*/*"})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                if not loc:
                    raise FetchError("Chuyển hướng không hợp lệ.")
                current = urljoin(current, loc)
                continue  # kiểm tra lại IP ở vòng lặp kế tiếp
            if resp.status != 200:
                raise FetchError(f"Máy chủ trả về HTTP {resp.status}.")
            length = resp.getheader("Content-Length")
            if length and length.isdigit() and int(length) > max_bytes:
                raise FileTooLarge(f"Tệp vượt quá giới hạn {max_bytes // (1024 * 1024)} MB.")
            total = 0
            dst.parent.mkdir(parents=True, exist_ok=True)
            with open(dst, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        out.close()
                        dst.unlink(missing_ok=True)
                        raise FileTooLarge(f"Tệp vượt quá giới hạn {max_bytes // (1024 * 1024)} MB.")
                    out.write(chunk)
            cd = resp.getheader("Content-Disposition") or ""
            name = ""
            if "filename=" in cd:
                name = cd.split("filename=")[-1].strip().strip('"; ')
            if not name:
                name = unquote(Path(urlsplit(current).path).name)
            return sanitize_filename(name, "document")
        except (OSError, http.client.HTTPException) as e:
            raise FetchError(f"Không tải được URL: {e}") from e
        finally:
            conn.close()
    raise FetchError("Quá nhiều lần chuyển hướng.")
