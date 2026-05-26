"""EPUB 生成。"""

from __future__ import annotations

import html
import uuid
from pathlib import Path
from typing import Sequence

from ebooklib import epub

from ..config import EpubConfig
from ..utils import ensure_dir, get_logger
from .chapter_splitter import Chapter

LOGGER = get_logger(__name__)


def _paragraph_html(body: str) -> str:
    parts = []
    for paragraph in body.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        lines = [html.escape(line) for line in paragraph.splitlines() if line.strip()]
        if not lines:
            continue
        parts.append("<p>" + "<br/>".join(lines) + "</p>")
    return "\n".join(parts)


def build_epub(
    chapters: Sequence[Chapter],
    title: str,
    author: str,
    language: str,
    output_path: Path,
    config: EpubConfig,
) -> Path:
    if not chapters:
        raise ValueError("没有章节可用于生成 EPUB")

    ensure_dir(output_path.parent)

    book = epub.EpubBook()
    book.set_identifier(str(uuid.uuid4()))
    book.set_title(title or "未命名书籍")
    book.set_language(language or "zh-CN")
    if author:
        book.add_author(author)

    style = """
    body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; line-height: 1.7; }
    h1 { font-size: 1.4em; margin-top: 1.2em; }
    p { text-indent: 2em; margin: 0.6em 0; }
    """
    css_item = epub.EpubItem(
        uid="style_default",
        file_name="style/default.css",
        media_type="text/css",
        content=style,
    )
    book.add_item(css_item)

    epub_chapters = []
    for chapter in chapters:
        file_name = f"chap_{chapter.index:03d}.xhtml"
        chap = epub.EpubHtml(
            title=chapter.title,
            file_name=file_name,
            lang=language,
        )
        body_html = _paragraph_html(chapter.body)
        chap.content = (
            f"<html><head><meta charset=\"utf-8\"/>"
            f"<link rel=\"stylesheet\" href=\"style/default.css\" type=\"text/css\"/>"
            f"<title>{html.escape(chapter.title)}</title></head>"
            f"<body><h1>{html.escape(chapter.title)}</h1>"
            f"{body_html}</body></html>"
        )
        chap.add_item(css_item)
        book.add_item(chap)
        epub_chapters.append(chap)

    if config.include_toc:
        book.toc = tuple(epub_chapters)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", *epub_chapters]

    epub.write_epub(str(output_path), book)
    LOGGER.info("EPUB 已生成：%s", output_path)
    return output_path
