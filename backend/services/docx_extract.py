"""DOCX 文本提取与简单的合并/写入工具。"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List

from docx import Document
from docx.enum.text import WD_BREAK

from ..utils import ensure_dir, get_logger

LOGGER = get_logger(__name__)


def extract_paragraphs(docx_path: Path) -> List[str]:
    """读取 docx 全部正文段落（含表格内文字），保持顺序。"""

    doc = Document(str(docx_path))
    paragraphs: List[str] = []

    for paragraph in doc.paragraphs:
        text = (paragraph.text or "").rstrip()
        if text:
            paragraphs.append(text)

    for table in doc.tables:
        for row in table.rows:
            cells: List[str] = []
            for cell in row.cells:
                cell_text = "".join(p.text for p in cell.paragraphs).strip()
                if cell_text:
                    cells.append(cell_text)
            if cells:
                paragraphs.append(" | ".join(cells))

    return paragraphs


def extract_text(docx_path: Path) -> str:
    return "\n".join(extract_paragraphs(docx_path))


def merge_docx_files(docx_paths: Iterable[Path], target: Path) -> Path:
    """简单合并多个 docx：按顺序复制段落与表格到新文档，分片之间插入分页符。"""

    docx_list = [Path(p) for p in docx_paths]
    if not docx_list:
        raise ValueError("没有可合并的 docx 文件")

    base = Document(str(docx_list[0]))
    for next_doc_path in docx_list[1:]:
        para = base.add_paragraph()
        para.add_run().add_break(WD_BREAK.PAGE)
        next_doc = Document(str(next_doc_path))
        for element in next_doc.element.body.iterchildren():
            base.element.body.append(element)

    ensure_dir(target.parent)
    base.save(str(target))
    LOGGER.info("已合并 %d 个 docx 到 %s", len(docx_list), target)
    return target


def write_paragraphs_as_docx(paragraphs: Iterable[str], target: Path, title: str = "") -> Path:
    ensure_dir(target.parent)
    doc = Document()
    if title:
        doc.add_heading(title, level=0)
    for paragraph in paragraphs:
        text = paragraph.strip()
        if text:
            doc.add_paragraph(text)
    doc.save(str(target))
    return target
