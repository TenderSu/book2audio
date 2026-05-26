"""下载与文件流接口。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from ..state import book_dir, book_exists, load_metadata


router = APIRouter(prefix="/api", tags=["downloads"])


def _resolve(book_id: str, rel: str) -> Path:
    base = book_dir(book_id)
    target = (base / rel).resolve()
    if base.resolve() not in target.parents and target != base.resolve():
        raise HTTPException(status_code=400, detail="路径越界")
    if not target.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    return target


def _artifact(book_id: str, name: str) -> Path:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    meta = load_metadata(book_id)
    rel = meta.artifacts.get(name)
    if not rel:
        raise HTTPException(status_code=404, detail=f"未生成 {name}")
    return _resolve(book_id, rel)


@router.get("/books/{book_id}/download/epub")
def download_epub(book_id: str):
    path = _artifact(book_id, "epub")
    return FileResponse(path, filename=path.name, media_type="application/epub+zip")


@router.get("/books/{book_id}/download/audio_zip")
def download_audio_zip(book_id: str):
    path = _artifact(book_id, "audio_zip")
    return FileResponse(path, filename=path.name, media_type="application/zip")


@router.get("/books/{book_id}/download/docx")
def download_docx(book_id: str):
    path = _artifact(book_id, "cleaned_docx")
    return FileResponse(
        path,
        filename=path.name,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@router.get("/books/{book_id}/download/raw_docx")
def download_raw_docx(book_id: str):
    path = _artifact(book_id, "raw_docx")
    return FileResponse(
        path,
        filename=path.name,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@router.get("/books/{book_id}/download/txt")
def download_txt(book_id: str):
    path = _artifact(book_id, "cleaned_txt")
    return FileResponse(path, filename=path.name, media_type="text/plain")


@router.get("/books/{book_id}/download/reports")
def download_reports(book_id: str):
    """将 reports 目录打成 zip 一次性下载。"""

    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    base = book_dir(book_id)
    reports = base / "reports"
    if not reports.exists():
        raise HTTPException(status_code=404, detail="尚无报告")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(reports.glob("*")):
            if path.is_file():
                zf.write(path, arcname=path.name)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename=reports_{book_id}.zip"},
    )


@router.get("/books/{book_id}/audio/{chapter_index}")
def stream_chapter_audio(book_id: str, chapter_index: int):
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    meta = load_metadata(book_id)
    for chapter in meta.chapters:
        if chapter.index == chapter_index:
            if not chapter.audio_file:
                raise HTTPException(status_code=404, detail="该章节音频尚未生成")
            path = _resolve(book_id, chapter.audio_file)
            return FileResponse(path, media_type="audio/mpeg", filename=path.name)
    raise HTTPException(status_code=404, detail="章节不存在")


@router.get("/books/{book_id}/file")
def download_file(book_id: str, path: str):
    """通过相对路径下载书籍目录下的任意产物（受限于书籍根目录）。"""

    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    target = _resolve(book_id, path)
    return FileResponse(target, filename=target.name)
