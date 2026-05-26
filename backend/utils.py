"""通用工具函数。"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional


_LOGGER_INITIALIZED = False


def init_logging(log_dir: Path, level: int = logging.INFO) -> None:
    """配置全局日志：同时输出到控制台与文件。"""

    global _LOGGER_INITIALIZED
    if _LOGGER_INITIALIZED:
        return
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"app_{datetime.now().strftime('%Y%m%d')}.log"
    fmt = "%(asctime)s [%(levelname)s] %(name)s - %(message)s"
    logging.basicConfig(
        level=level,
        format=fmt,
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )
    _LOGGER_INITIALIZED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


_INVALID_FS_CHARS = re.compile(r"[\\/:*?\"<>|\u0000-\u001f]")


def sanitize_filename(name: str, fallback: str = "untitled") -> str:
    name = (name or "").strip()
    name = _INVALID_FS_CHARS.sub("_", name)
    name = name.replace("\n", " ").replace("\r", " ").strip()
    name = re.sub(r"\s+", " ", name)
    if not name:
        return fallback
    return name[:80]


def generate_book_id(title: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    cleaned = sanitize_filename(title, "book")
    short = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "_", cleaned).strip("_")
    short = short[:20] or "book"
    return f"{stamp}_{short}"


def md5_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def human_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024 or unit == "GB":
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} GB"


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_write_text(path: Path, content: str) -> None:
    ensure_dir(path.parent)
    path.write_text(content, encoding="utf-8")


def read_text(path: Path, default: Optional[str] = None) -> str:
    if not path.exists():
        if default is None:
            raise FileNotFoundError(path)
        return default
    return path.read_text(encoding="utf-8")
