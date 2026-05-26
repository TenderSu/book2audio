"""按章节标题或固定字数切分清洗后的文本。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence

from ..config import ChapterConfig
from ..utils import ensure_dir, sanitize_filename


# 章节匹配规则：从严到松
_CHAPTER_PATTERNS = [
    re.compile(r"^\s*第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[章回卷篇部节]\s*[^\n]{0,80}$"),
    re.compile(r"^\s*第\s*[0-9]+\s*[Cc]hapter\s*[^\n]{0,80}$"),
    re.compile(r"^\s*[上中下]\s*[篇卷部]\s*[^\n]{0,80}$"),
    re.compile(r"^\s*卷\s*[0-9一二三四五六七八九十百千万零〇]+\s*[^\n]{0,80}$"),
    re.compile(r"^\s*(序|序言|前言|引言|楔子|后记|跋|附录|致谢|目录|出版后记)[^\n]{0,40}$"),
    re.compile(r"^\s*Chapter\s+[0-9IVXLCM]+[^\n]{0,80}$", re.IGNORECASE),
    re.compile(r"^\s*Part\s+[0-9IVXLCM]+[^\n]{0,80}$", re.IGNORECASE),
]


@dataclass
class Chapter:
    index: int
    title: str
    body: str

    @property
    def char_count(self) -> int:
        return len(self.body)

    def filename(self) -> str:
        clean = sanitize_filename(self.title, f"chapter_{self.index:03d}")
        return f"{self.index:03d}_{clean}.txt"


def _looks_like_chapter_title(line: str) -> bool:
    text = line.strip()
    if not text:
        return False
    if len(text) > 80:
        return False
    return any(p.match(text) for p in _CHAPTER_PATTERNS)


def split_by_chapter(text: str, config: ChapterConfig) -> tuple[List[Chapter], str]:
    """切分章节。返回 (章节列表, 方式)：by_title | by_chars。"""

    if not text.strip():
        return [], "empty"

    if config.detect_chapters:
        chapters = _split_by_titles(text, config)
        if chapters:
            return chapters, "by_title"

    return _split_by_chars(text, config), "by_chars"


def _split_by_titles(text: str, config: ChapterConfig) -> List[Chapter]:
    lines = text.splitlines()
    title_indices: List[int] = []
    for i, line in enumerate(lines):
        if _looks_like_chapter_title(line):
            title_indices.append(i)

    if not title_indices:
        return []

    chapters: List[Chapter] = []
    # 前言部分（标题之前的文字）
    if title_indices[0] > 0:
        preface_body = "\n".join(lines[: title_indices[0]]).strip()
        if preface_body:
            chapters.append(Chapter(index=1, title="前言", body=preface_body))

    for idx, start in enumerate(title_indices):
        end = title_indices[idx + 1] if idx + 1 < len(title_indices) else len(lines)
        title = lines[start].strip()
        body_lines = lines[start + 1 : end]
        body = "\n".join(body_lines).strip()
        chapters.append(Chapter(index=len(chapters) + 1, title=title, body=body))

    # 合并过短章节到下一节
    chapters = _merge_short_chapters(chapters, config.min_chapter_chars)
    # 拆分过长章节
    chapters = _split_long_chapters(chapters, config.fallback_max_chars_per_chapter)
    # 重新编号
    for new_index, chapter in enumerate(chapters, start=1):
        chapter.index = new_index
    return chapters


def _merge_short_chapters(chapters: List[Chapter], min_chars: int) -> List[Chapter]:
    if not chapters or min_chars <= 0:
        return chapters
    merged: List[Chapter] = []
    pending: Optional[Chapter] = None
    for chapter in chapters:
        if pending is None:
            pending = chapter
            continue
        if len(pending.body) < min_chars:
            pending = Chapter(
                index=pending.index,
                title=pending.title,
                body=(pending.body + "\n\n" + chapter.title + "\n" + chapter.body).strip(),
            )
        else:
            merged.append(pending)
            pending = chapter
    if pending is not None:
        merged.append(pending)
    return merged


def _split_long_chapters(chapters: Sequence[Chapter], max_chars: int) -> List[Chapter]:
    if max_chars <= 0:
        return list(chapters)
    result: List[Chapter] = []
    for chapter in chapters:
        if len(chapter.body) <= max_chars:
            result.append(chapter)
            continue
        parts = _chunk_by_paragraph(chapter.body, max_chars)
        if len(parts) == 1:
            result.append(chapter)
            continue
        for sub_index, body_part in enumerate(parts, start=1):
            result.append(
                Chapter(
                    index=chapter.index,
                    title=f"{chapter.title}（{sub_index}/{len(parts)}）",
                    body=body_part,
                )
            )
    return result


def _chunk_by_paragraph(text: str, max_chars: int) -> List[str]:
    paragraphs = text.split("\n\n")
    chunks: List[str] = []
    buffer = ""
    for paragraph in paragraphs:
        candidate = paragraph if not buffer else buffer + "\n\n" + paragraph
        if len(candidate) <= max_chars:
            buffer = candidate
        else:
            if buffer:
                chunks.append(buffer)
            if len(paragraph) <= max_chars:
                buffer = paragraph
            else:
                # 段落本身过长，按字数硬切
                for i in range(0, len(paragraph), max_chars):
                    chunks.append(paragraph[i : i + max_chars])
                buffer = ""
    if buffer:
        chunks.append(buffer)
    return chunks


def _split_by_chars(text: str, config: ChapterConfig) -> List[Chapter]:
    max_chars = max(1000, config.fallback_max_chars_per_chapter)
    pieces = _chunk_by_paragraph(text, max_chars)
    return [
        Chapter(index=i + 1, title=f"第{i + 1:02d}节", body=piece) for i, piece in enumerate(pieces)
    ]


def write_chapters(chapters: Sequence[Chapter], target_dir: Path) -> List[Path]:
    ensure_dir(target_dir)
    paths: List[Path] = []
    seen_names: dict[str, int] = {}
    for chapter in chapters:
        name = chapter.filename()
        # 防止重名
        if name in seen_names:
            seen_names[name] += 1
            stem = name.rsplit(".", 1)[0]
            name = f"{stem}_{seen_names[name]}.txt"
        else:
            seen_names[name] = 0
        path = target_dir / name
        body = chapter.body
        if chapter.title and not body.startswith(chapter.title):
            body = chapter.title + "\n\n" + body
        path.write_text(body, encoding="utf-8")
        paths.append(path)
    return paths
