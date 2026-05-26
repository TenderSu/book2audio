"""书籍元数据的本地持久化与并发安全的状态访问。"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .config import get_config
from .models import BookIssue, BookMetadata, BookStatus, ChapterInfo


_LOCKS: Dict[str, threading.RLock] = {}
_GLOBAL_LOCK = threading.RLock()


def _book_lock(book_id: str) -> threading.RLock:
    with _GLOBAL_LOCK:
        if book_id not in _LOCKS:
            _LOCKS[book_id] = threading.RLock()
        return _LOCKS[book_id]


def book_dir(book_id: str) -> Path:
    cfg = get_config()
    return cfg.output_dir / book_id


def metadata_path(book_id: str) -> Path:
    return book_dir(book_id) / "metadata.json"


def list_books() -> List[BookMetadata]:
    cfg = get_config()
    if not cfg.output_dir.exists():
        return []
    books: List[BookMetadata] = []
    for child in sorted(cfg.output_dir.iterdir()):
        if not child.is_dir():
            continue
        meta_file = child / "metadata.json"
        if not meta_file.exists():
            continue
        try:
            books.append(load_metadata(child.name))
        except Exception:
            continue
    return books


def _serialize(meta: BookMetadata) -> str:
    data = meta.model_dump(mode="json")
    return json.dumps(data, ensure_ascii=False, indent=2)


def save_metadata(meta: BookMetadata) -> None:
    with _book_lock(meta.book_id):
        target = metadata_path(meta.book_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        meta.updated_at = datetime.now()
        target.write_text(_serialize(meta), encoding="utf-8")


def load_metadata(book_id: str) -> BookMetadata:
    target = metadata_path(book_id)
    if not target.exists():
        raise FileNotFoundError(f"书籍不存在: {book_id}")
    raw = json.loads(target.read_text(encoding="utf-8"))
    return BookMetadata.model_validate(raw)


def book_exists(book_id: str) -> bool:
    return metadata_path(book_id).exists()


def update_metadata(book_id: str, **fields) -> BookMetadata:
    with _book_lock(book_id):
        meta = load_metadata(book_id)
        for key, value in fields.items():
            setattr(meta, key, value)
        save_metadata(meta)
        return meta


def set_status(
    book_id: str,
    status: BookStatus,
    progress: Optional[float] = None,
    message: Optional[str] = None,
    error: Optional[str] = None,
) -> BookMetadata:
    with _book_lock(book_id):
        meta = load_metadata(book_id)
        meta.status = status
        if progress is not None:
            meta.progress = max(0.0, min(100.0, float(progress)))
        if message is not None:
            meta.progress_message = message
        if error is not None:
            meta.error = error
        save_metadata(meta)
        return meta


def add_artifact(book_id: str, name: str, path: Path) -> None:
    with _book_lock(book_id):
        meta = load_metadata(book_id)
        bdir = book_dir(book_id)
        try:
            rel = path.relative_to(bdir)
            meta.artifacts[name] = str(rel)
        except ValueError:
            meta.artifacts[name] = str(path)
        save_metadata(meta)


def update_chapters(book_id: str, chapters: Iterable[ChapterInfo]) -> None:
    with _book_lock(book_id):
        meta = load_metadata(book_id)
        meta.chapters = list(chapters)
        save_metadata(meta)


def update_chapter_audio(book_id: str, index: int, audio_file: Optional[str], status: str) -> None:
    with _book_lock(book_id):
        meta = load_metadata(book_id)
        for chapter in meta.chapters:
            if chapter.index == index:
                chapter.audio_file = audio_file
                chapter.audio_status = status
                break
        save_metadata(meta)


def add_issue(
    book_id: str,
    *,
    level: str,
    stage: str,
    message: str,
    detail: Optional[str] = None,
) -> None:
    """追加一条"需要用户关注"的问题，由前端「问题报告」页读取。"""

    with _book_lock(book_id):
        meta = load_metadata(book_id)
        meta.issues.append(
            BookIssue(level=level, stage=stage, message=message, detail=detail)
        )
        save_metadata(meta)


def replace_issues(book_id: str, issues: Iterable[BookIssue]) -> None:
    """重设问题列表（例如重跑时清空旧问题）。"""

    with _book_lock(book_id):
        meta = load_metadata(book_id)
        meta.issues = list(issues)
        save_metadata(meta)
