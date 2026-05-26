"""书籍处理流程涉及的数据模型。"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class BookStatus(str, Enum):
    CREATED = "created"
    UPLOADED = "uploaded"
    QUEUED = "queued"
    QUALITY_CHECK = "quality_check"
    SPLITTING_PDF = "splitting_pdf"
    CONVERTING = "converting"
    EXTRACTING = "extracting"
    CLEANING = "cleaning"
    CHAPTERING = "chaptering"
    GENERATING_EPUB = "generating_epub"
    GENERATING_AUDIO = "generating_audio"
    PACKAGING = "packaging"
    DONE = "done"
    FAILED = "failed"


PROGRESS_ORDER: List[BookStatus] = [
    BookStatus.CREATED,
    BookStatus.UPLOADED,
    BookStatus.QUEUED,
    BookStatus.QUALITY_CHECK,
    BookStatus.SPLITTING_PDF,
    BookStatus.CONVERTING,
    BookStatus.EXTRACTING,
    BookStatus.CLEANING,
    BookStatus.CHAPTERING,
    BookStatus.GENERATING_EPUB,
    BookStatus.GENERATING_AUDIO,
    BookStatus.PACKAGING,
    BookStatus.DONE,
]


class ChapterInfo(BaseModel):
    index: int
    title: str
    file: str  # relative path under text/chapters
    char_count: int = 0
    audio_file: Optional[str] = None  # relative under audio/
    audio_status: str = "pending"  # pending / done / failed


class BookIssue(BaseModel):
    """处理过程中暴露给用户的"需要关注的问题"，由前端「问题报告」页展示。"""

    level: str = "warning"  # info / warning / error
    stage: str = ""  # quality_check / converting / extracting / cleaning / chaptering / audio / packaging
    message: str = ""
    detail: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now)


class BookMetadata(BaseModel):
    book_id: str
    title: str
    author: str = ""
    voice: str = "zh-CN-XiaoxiaoNeural"
    status: BookStatus = BookStatus.CREATED
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
    progress: float = 0.0
    progress_message: str = ""
    source_pdf: Optional[str] = None
    source_size_bytes: int = 0
    source_md5: Optional[str] = None
    pdf_pages: int = 0
    pdf_split_parts: int = 0
    aliyun_task_ids: List[str] = Field(default_factory=list)
    chapters: List[ChapterInfo] = Field(default_factory=list)
    artifacts: Dict[str, str] = Field(default_factory=dict)  # name -> relative path
    issues: List[BookIssue] = Field(default_factory=list)
    extra: Dict[str, Any] = Field(default_factory=dict)


class BookCreate(BaseModel):
    title: str
    author: str = ""
    voice: str = "zh-CN-XiaoxiaoNeural"


class StatusResponse(BaseModel):
    book_id: str
    status: BookStatus
    progress: float
    progress_message: str
    error: Optional[str] = None
    updated_at: datetime
    artifacts: Dict[str, str] = Field(default_factory=dict)
    chapters: List[ChapterInfo] = Field(default_factory=list)
