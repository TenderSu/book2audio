"""书籍管理相关 API。"""

from __future__ import annotations

import shutil
from typing import List

from fastapi import APIRouter, File, HTTPException, UploadFile

from ..models import BookCreate, BookMetadata, BookStatus, ChapterInfo, StatusResponse
from ..services.tts import list_voices
from ..state import (
    book_dir,
    book_exists,
    list_books,
    load_metadata,
    save_metadata,
)
from ..utils import ensure_dir, generate_book_id, md5_file


router = APIRouter(prefix="/api", tags=["books"])


@router.get("/voices")
async def get_voices() -> List[dict]:
    """Edge TTS 中文音色清单。"""

    try:
        voices = await list_voices()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"获取音色失败：{exc}") from exc
    return voices


@router.get("/books", response_model=List[BookMetadata])
def get_books() -> List[BookMetadata]:
    return list_books()


@router.post("/books", response_model=BookMetadata)
def create_book(payload: BookCreate) -> BookMetadata:
    if not payload.title.strip():
        raise HTTPException(status_code=400, detail="书名不能为空")
    book_id = generate_book_id(payload.title)
    target_dir = book_dir(book_id)
    if target_dir.exists():
        raise HTTPException(status_code=409, detail="书籍 ID 已存在，请重试")
    ensure_dir(target_dir)
    meta = BookMetadata(
        book_id=book_id,
        title=payload.title.strip(),
        author=payload.author.strip(),
        voice=payload.voice.strip() or "zh-CN-XiaoxiaoNeural",
        status=BookStatus.CREATED,
        progress=0.0,
        progress_message="书籍已创建",
    )
    save_metadata(meta)
    return meta


@router.get("/books/{book_id}", response_model=BookMetadata)
def get_book(book_id: str) -> BookMetadata:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    return load_metadata(book_id)


@router.delete("/books/{book_id}")
def delete_book(book_id: str) -> dict:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    target = book_dir(book_id)
    if target.exists():
        shutil.rmtree(target)
    return {"ok": True}


@router.post("/books/{book_id}/upload", response_model=BookMetadata)
async def upload_pdf(book_id: str, file: UploadFile = File(...)) -> BookMetadata:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="仅支持 PDF 文件")
    base = book_dir(book_id)
    source_dir = ensure_dir(base / "source")
    target = source_dir / "original.pdf"
    with target.open("wb") as fh:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            fh.write(chunk)
    meta = load_metadata(book_id)
    meta.source_pdf = str(target.relative_to(base))
    meta.source_size_bytes = target.stat().st_size
    meta.source_md5 = md5_file(target)
    meta.status = BookStatus.UPLOADED
    meta.progress = 2.0
    meta.progress_message = "PDF 已上传，等待开始处理"
    save_metadata(meta)
    return meta


@router.get("/books/{book_id}/status", response_model=StatusResponse)
def get_status(book_id: str) -> StatusResponse:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    meta = load_metadata(book_id)
    return StatusResponse(
        book_id=meta.book_id,
        status=meta.status,
        progress=meta.progress,
        progress_message=meta.progress_message,
        error=meta.error,
        updated_at=meta.updated_at,
        artifacts=meta.artifacts,
        chapters=meta.chapters,
    )


@router.get("/books/{book_id}/chapters", response_model=List[ChapterInfo])
def get_chapters(book_id: str) -> List[ChapterInfo]:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    return load_metadata(book_id).chapters


@router.get("/books/{book_id}/chapters/{chapter_index}")
def get_chapter_text(book_id: str, chapter_index: int) -> dict:
    if not book_exists(book_id):
        raise HTTPException(status_code=404, detail="书籍不存在")
    meta = load_metadata(book_id)
    base = book_dir(book_id)
    for chapter in meta.chapters:
        if chapter.index == chapter_index:
            text_path = base / chapter.file
            if not text_path.exists():
                raise HTTPException(status_code=404, detail="章节文本缺失")
            return {
                "index": chapter.index,
                "title": chapter.title,
                "content": text_path.read_text(encoding="utf-8"),
                "audio_file": chapter.audio_file,
                "audio_status": chapter.audio_status,
                "char_count": chapter.char_count,
            }
    raise HTTPException(status_code=404, detail="章节不存在")
