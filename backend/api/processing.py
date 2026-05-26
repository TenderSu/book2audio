"""处理流程的启动 API。"""

from __future__ import annotations

import threading
from typing import Dict

from fastapi import APIRouter, HTTPException

from ..models import BookMetadata, BookStatus
from ..pipeline import run_pipeline
from ..state import book_exists, load_metadata, set_status
from ..utils import get_logger

LOGGER = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["processing"])


_RUNNING: Dict[str, threading.Thread] = {}
_LOCK = threading.Lock()


def _spawn(book_id: str) -> None:
    def target() -> None:
        try:
            run_pipeline(book_id)
        except Exception:  # noqa: BLE001
            LOGGER.exception("流水线异常：%s", book_id)
        finally:
            with _LOCK:
                _RUNNING.pop(book_id, None)

    thread = threading.Thread(target=target, name=f"pipeline-{book_id}", daemon=True)
    with _LOCK:
        _RUNNING[book_id] = thread
    thread.start()


@router.post("/books/{book_id}/process", response_model=BookMetadata)
def start_processing(book_id: str) -> BookMetadata:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    meta = load_metadata(book_id)
    if not meta.source_pdf:
        raise HTTPException(status_code=400, detail="请先上传 PDF")
    with _LOCK:
        if book_id in _RUNNING and _RUNNING[book_id].is_alive():
            raise HTTPException(status_code=409, detail="当前书籍正在处理中")

    set_status(book_id, status=BookStatus.QUEUED, progress=3, message="排队中")
    _spawn(book_id)
    return load_metadata(book_id)


@router.post("/books/{book_id}/resume", response_model=BookMetadata)
def resume_processing(book_id: str) -> BookMetadata:
    """从失败状态重新处理（沿用现有产物）。"""

    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    meta = load_metadata(book_id)
    if meta.status == BookStatus.DONE:
        return meta
    return start_processing(book_id)


def is_running(book_id: str) -> bool:
    with _LOCK:
        thread = _RUNNING.get(book_id)
        return bool(thread and thread.is_alive())
