"""full_text 模式的文本清洗。

基础规则：
1. 删除多余空格 / 连续空行
2. 删除纯页码行
3. 删除重复出现的页眉页脚短文本
4. 合并自然段内错误换行
5. 删除明显扫描噪声
6. 统一中文标点
7. 修正常见 OCR 错误
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Sequence

from ..config import CleaningConfig


_END_PUNCT = "。！？；：”’）》】.!?;:）"  # 句末标点（中英）
_SOFT_END_PUNCT = "，、,"  # 弱标点，按规则可能合并


_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

_PAGE_NUMBER_PATTERNS = [
    re.compile(r"^\s*[-—–\.·•\*]*\s*[0-9]{1,4}\s*[-—–\.·•\*]*\s*$"),
    re.compile(r"^\s*第\s*[0-9]{1,4}\s*页\s*$"),
    re.compile(r"^\s*Page\s+[0-9]{1,4}\s*$", re.IGNORECASE),
    re.compile(r"^\s*[0-9]{1,4}\s*/\s*[0-9]{1,4}\s*$"),
]

_PUNCTUATION_MAP = {
    ",": "，",
    "?": "？",
    "!": "！",
    ";": "；",
    ":": "：",
}

_OCR_FIX_PAIRS = [
    ("０", "0"), ("１", "1"), ("２", "2"), ("３", "3"), ("４", "4"),
    ("５", "5"), ("６", "6"), ("７", "7"), ("８", "8"), ("９", "9"),
    ("、、", "、"),
    ("，，", "，"),
    ("。。", "。"),
    ("：：", "："),
    ("；；", "；"),
    ("！！", "！"),
    ("？？", "？"),
]

_NOISE_LINE_PATTERNS = [
    re.compile(r"^[\s_\-—–·.\*]+$"),
    re.compile(r"^[a-zA-Z]{0,3}$"),
]

# 章节标题样式：用于段落合并时识别"不该被合并"的标题行
_CHAPTER_TITLE_PATTERNS = [
    re.compile(r"^\s*第\s*[0-9一二三四五六七八九十百千万零〇两]+\s*[章回卷篇部节]"),
    re.compile(r"^\s*[上中下]\s*[篇卷部]"),
    re.compile(r"^\s*卷\s*[0-9一二三四五六七八九十百千万零〇]+"),
    re.compile(r"^\s*(序|序言|前言|引言|楔子|后记|跋|附录|致谢|目录|出版后记)\s*$"),
    re.compile(r"^\s*Chapter\s+[0-9IVXLCM]+", re.IGNORECASE),
    re.compile(r"^\s*Part\s+[0-9IVXLCM]+", re.IGNORECASE),
]


def _looks_like_chapter_title(line: str) -> bool:
    text = line.strip()
    if not text or len(text) > 40:
        return False
    return any(p.match(text) for p in _CHAPTER_TITLE_PATTERNS)


@dataclass
class CleaningStats:
    original_chars: int = 0
    cleaned_chars: int = 0
    removed_blank_lines: int = 0
    merged_paragraphs: int = 0
    removed_page_numbers: int = 0
    removed_header_footer_candidates: List[str] = field(default_factory=list)
    ocr_warnings: List[str] = field(default_factory=list)


def _normalize_whitespace(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_FULLWIDTH_DIGITS)
    text = text.replace("\u3000", " ").replace("\xa0", " ").replace("\t", " ")
    text = re.sub(r"[ ]{2,}", " ", text)
    return text


def _is_page_number(line: str) -> bool:
    s = line.strip().translate(_FULLWIDTH_DIGITS)
    if not s:
        return False
    return any(p.match(s) for p in _PAGE_NUMBER_PATTERNS)


def _is_noise_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    return any(p.match(s) for p in _NOISE_LINE_PATTERNS)


def _detect_repeated_short_lines(lines: Sequence[str], config: CleaningConfig) -> List[str]:
    counter: Counter[str] = Counter()
    for raw in lines:
        stripped = raw.strip()
        if not stripped or len(stripped) > config.header_footer_max_length:
            continue
        if _is_page_number(stripped):
            continue
        counter[stripped] += 1
    repeated = [text for text, count in counter.items() if count >= config.min_repeat_header_count]
    repeated.sort(key=lambda t: counter[t], reverse=True)
    return repeated


def _should_merge_with_next(line: str, next_line: str) -> bool:
    if not line:
        return False
    last_char = line[-1]
    if last_char in _END_PUNCT:
        return False
    # 当前行是章节标题：保持独立
    if _looks_like_chapter_title(line):
        return False
    # 下一行是章节标题：当前行不应该并入它
    if _looks_like_chapter_title(next_line):
        return False
    return True


def _normalize_punctuation(text: str) -> str:
    chars = list(text)
    n = len(chars)
    for i, ch in enumerate(chars):
        if ch in _PUNCTUATION_MAP:
            prev_ch = chars[i - 1] if i > 0 else ""
            next_ch = chars[i + 1] if i + 1 < n else ""
            if ch == "." and prev_ch.isdigit() and next_ch.isdigit():
                continue  # 浮点数小数点
            if "\u4e00" <= prev_ch <= "\u9fff" or "\u4e00" <= next_ch <= "\u9fff":
                chars[i] = _PUNCTUATION_MAP[ch]
    return "".join(chars)


def _apply_ocr_fixes(text: str) -> str:
    for src, dst in _OCR_FIX_PAIRS:
        text = text.replace(src, dst)
    return text


def clean_text(paragraphs: Iterable[str], config: CleaningConfig) -> tuple[str, CleaningStats]:
    """对段落列表做 full_text 清洗，返回 (清洗后文本, 统计信息)。"""

    stats = CleaningStats()
    lines: List[str] = []
    for paragraph in paragraphs:
        for line in paragraph.splitlines():
            lines.append(line)
    raw_text = "\n".join(lines)
    stats.original_chars = len(raw_text)

    repeated_headers: List[str] = []
    if config.remove_headers_footers:
        repeated_headers = _detect_repeated_short_lines(lines, config)
        stats.removed_header_footer_candidates = repeated_headers

    cleaned_lines: List[str] = []
    for raw_line in lines:
        line = _normalize_whitespace(raw_line).strip()
        if not line:
            stats.removed_blank_lines += 1
            cleaned_lines.append("")
            continue
        if config.remove_page_numbers and _is_page_number(line):
            stats.removed_page_numbers += 1
            continue
        if _is_noise_line(line):
            stats.removed_blank_lines += 1
            continue
        if (
            config.remove_headers_footers
            and len(line) <= config.header_footer_max_length
            and line in repeated_headers
        ):
            continue
        cleaned_lines.append(line)

    # 合并自然段内错误换行
    merged: List[str] = []
    buffer = ""
    merged_count = 0
    for line in cleaned_lines:
        if not line:
            if buffer:
                merged.append(buffer)
                buffer = ""
            continue
        if not buffer:
            buffer = line
            continue
        if config.merge_broken_paragraphs and _should_merge_with_next(buffer, line):
            # 中文行与中文行直接拼接，不补空格
            if (
                buffer
                and "\u4e00" <= buffer[-1] <= "\u9fff"
                and "\u4e00" <= line[0] <= "\u9fff"
            ):
                buffer = buffer + line
            else:
                buffer = buffer + line
            merged_count += 1
        else:
            merged.append(buffer)
            buffer = line
    if buffer:
        merged.append(buffer)
    stats.merged_paragraphs = merged_count

    # 应用标点 / OCR 修复
    final_paragraphs: List[str] = []
    for paragraph in merged:
        text = paragraph
        if config.normalize_punctuation:
            text = _normalize_punctuation(text)
        text = _apply_ocr_fixes(text)
        if config.remove_extra_spaces:
            text = re.sub(r"\s+", " ", text).strip()
        if text:
            final_paragraphs.append(text)

    final_text = "\n\n".join(final_paragraphs)
    stats.cleaned_chars = len(final_text)
    return final_text, stats


def render_cleaning_report(stats: CleaningStats) -> str:
    lines = [
        "# 文本清洗报告",
        "",
        f"- 原始字符数：{stats.original_chars}",
        f"- 清洗后字符数：{stats.cleaned_chars}",
        f"- 删除空/噪声行数：{stats.removed_blank_lines}",
        f"- 合并段落次数：{stats.merged_paragraphs}",
        f"- 删除疑似页码行数：{stats.removed_page_numbers}",
    ]
    if stats.removed_header_footer_candidates:
        lines.append("- 疑似页眉/页脚候选：")
        for candidate in stats.removed_header_footer_candidates[:30]:
            lines.append(f"  - `{candidate}`")
    if stats.ocr_warnings:
        lines.append("- OCR 异常告警：")
        for warning in stats.ocr_warnings:
            lines.append(f"  - {warning}")
    return "\n".join(lines)
