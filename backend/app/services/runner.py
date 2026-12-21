"""Chạy mỗi mục chuyển đổi trong tiến trình riêng (spawn): cô lập OCR/LibreOffice, giới hạn thời gian và RAM."""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
import queue
import signal
import time
import traceback
from typing import Callable

log = logging.getLogger(__name__)


def _child(spec: dict, q, max_mem_mb: int) -> None:
    try:
        if hasattr(os, "setsid"):
            os.setsid()  # nhóm tiến trình riêng để có thể kill cả cây (tesseract, soffice)
        if max_mem_mb > 0:
            try:
                import resource

                lim = max_mem_mb * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_AS, (lim, lim))
            except Exception:  # noqa: BLE001
                pass
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from .pipeline import process_item

        result = process_item(spec, lambda stage, msg: q.put(("progress", stage, msg)))
        q.put(("result", result))
    except BaseException as e:  # noqa: BLE001
        log.exception("Lỗi trong tiến trình chuyển đổi")
        q.put(("error", type(e).__name__, str(e), traceback.format_exc()[-1500:]))


def _kill(proc: mp.Process) -> None:
    try:
        if hasattr(os, "killpg") and proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


class IsolatedError(Exception):
    pass


def run_isolated(spec: dict, on_progress: Callable[[str, str], None], timeout: int, max_mem_mb: int = 0) -> dict:
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    proc = ctx.Process(target=_child, args=(spec, q, max_mem_mb), daemon=True)
    proc.start()
    deadline = time.time() + timeout
    result = None
    try:
        while True:
            try:
                msg = q.get(timeout=0.5)
            except queue.Empty:
                if time.time() > deadline:
                    _kill(proc)
                    raise IsolatedError(f"Vượt quá thời gian xử lý tối đa ({timeout}s).")
                if not proc.is_alive():
                    try:
                        msg = q.get(timeout=0.5)
                    except queue.Empty:
                        raise IsolatedError("Tiến trình xử lý kết thúc đột ngột (có thể do hết bộ nhớ).")
                else:
                    continue
            if msg[0] == "progress":
                on_progress(msg[1], msg[2])
            elif msg[0] == "result":
                result = msg[1]
                break
            elif msg[0] == "error":
                raise IsolatedError(msg[2] or msg[1])
    finally:
        proc.join(timeout=5)
        if proc.is_alive():
            _kill(proc)
    return result
