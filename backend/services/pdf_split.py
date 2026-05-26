"""PDF 拆分：将超出阿里云接口体积上限的 PDF 拆为多份。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List

import fitz  # PyMuPDF

from ..utils import ensure_dir, get_logger

LOGGER = get_logger(__name__)


@dataclass
class SplitResult:
    parts: List[Path]
    page_ranges: List[tuple[int, int]]  # (start_page, end_page) 1-based inclusive


def need_split(pdf_path: Path, max_part_size_mb: int) -> bool:
    size_mb = pdf_path.stat().st_size / (1024 * 1024)
    return size_mb > max_part_size_mb


def split_pdf(pdf_path: Path, output_dir: Path, max_part_size_mb: int) -> SplitResult:
    """按页数估算切分 PDF，每个分片体积力争 <= max_part_size_mb。"""

    ensure_dir(output_dir)
    if not pdf_path.exists():
        raise FileNotFoundError(pdf_path)

    src = fitz.open(pdf_path)
    try:
        total_pages = src.page_count
        total_size = pdf_path.stat().st_size
        if total_pages == 0:
            raise ValueError("PDF 页数为 0，无法拆分")

        avg_page_size = total_size / total_pages
        target_bytes = max(1, int(max_part_size_mb * 1024 * 1024))
        pages_per_part = max(1, int(target_bytes // max(avg_page_size, 1)))

        parts: List[Path] = []
        ranges: List[tuple[int, int]] = []
        part_index = 1
        start = 0
        while start < total_pages:
            end = min(start + pages_per_part, total_pages) - 1
            part_doc = fitz.open()
            part_doc.insert_pdf(src, from_page=start, to_page=end)
            part_path = output_dir / f"part_{part_index:03d}.pdf"
            part_doc.save(part_path)
            part_doc.close()
            parts.append(part_path)
            ranges.append((start + 1, end + 1))
            LOGGER.info("生成分片 %s（页 %d-%d，大小 %.2f MB）", part_path.name, start + 1, end + 1,
                        part_path.stat().st_size / (1024 * 1024))
            start = end + 1
            part_index += 1
    finally:
        src.close()

    # 若某些分片仍超限（含巨幅彩图等情况），再做一次二次细分。
    refined: List[Path] = []
    refined_ranges: List[tuple[int, int]] = []
    for path, (a, b) in zip(parts, ranges):
        if path.stat().st_size <= target_bytes:
            refined.append(path)
            refined_ranges.append((a, b))
            continue
        LOGGER.warning("分片 %s 仍超限（%.2f MB），二次细分。", path.name, path.stat().st_size / 1024 / 1024)
        sub_doc = fitz.open(path)
        try:
            for sub_start in range(0, sub_doc.page_count, 1):
                sub = fitz.open()
                sub.insert_pdf(sub_doc, from_page=sub_start, to_page=sub_start)
                sub_path = output_dir / f"{path.stem}_p{sub_start + 1:03d}.pdf"
                sub.save(sub_path)
                sub.close()
                refined.append(sub_path)
                refined_ranges.append((a + sub_start, a + sub_start))
        finally:
            sub_doc.close()
        path.unlink(missing_ok=True)

    return SplitResult(parts=refined, page_ranges=refined_ranges)
