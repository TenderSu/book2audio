"""PDF 质检：检测空白页、模糊页、重复页、倒置页、页码异常等。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import fitz  # PyMuPDF

from ..config import PDFConfig
from ..utils import get_logger

LOGGER = get_logger(__name__)


@dataclass
class PageIssue:
    page_number: int  # 1-based
    kind: str
    detail: str = ""


@dataclass
class PDFQualityReport:
    file_path: str
    file_size_bytes: int
    total_pages: int = 0
    is_readable: bool = True
    error: Optional[str] = None
    blank_pages: List[int] = field(default_factory=list)
    blurry_pages: List[int] = field(default_factory=list)
    duplicate_groups: List[List[int]] = field(default_factory=list)
    rotated_pages: List[Tuple[int, int]] = field(default_factory=list)
    abnormal_size_pages: List[int] = field(default_factory=list)
    crop_warning_pages: List[int] = field(default_factory=list)
    page_number_issues: List[str] = field(default_factory=list)
    no_text_pages: List[int] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)


def _laplacian_variance(samples: List[int], width: int, height: int) -> float:
    """对单通道 8 位灰度数据做拉普拉斯方差近似，作为清晰度指标。"""

    if width <= 2 or height <= 2:
        return 0.0
    step = max(1, min(width, height) // 200)
    values: List[float] = []
    for y in range(step, height - step, step):
        row_start = y * width
        prev_start = (y - step) * width
        next_start = (y + step) * width
        for x in range(step, width - step, step):
            center = samples[row_start + x]
            v = (
                samples[row_start + x - step]
                + samples[row_start + x + step]
                + samples[prev_start + x]
                + samples[next_start + x]
                - 4 * center
            )
            values.append(float(v))
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / len(values)
    return var


def _page_to_grayscale_samples(page: fitz.Page, dpi: int) -> Tuple[List[int], int, int]:
    matrix = fitz.Matrix(dpi / 72.0, dpi / 72.0)
    pix = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False)
    return list(pix.samples), pix.width, pix.height


def _white_pixel_ratio(samples: List[int]) -> float:
    if not samples:
        return 1.0
    white_count = sum(1 for s in samples if s >= 240)
    return white_count / len(samples)


def _phash(samples: List[int], width: int, height: int, size: int = 8) -> str:
    """简化版 average-hash，用于检测重复页。"""

    if width <= 0 or height <= 0 or not samples:
        return ""
    block_w = max(1, width // size)
    block_h = max(1, height // size)
    cells: List[float] = []
    for by in range(size):
        for bx in range(size):
            x_start = bx * block_w
            y_start = by * block_h
            total = 0
            count = 0
            for y in range(y_start, min(y_start + block_h, height)):
                row = y * width
                for x in range(x_start, min(x_start + block_w, width)):
                    total += samples[row + x]
                    count += 1
            cells.append(total / count if count else 0)
    avg = sum(cells) / len(cells) if cells else 0
    bits = ["1" if c >= avg else "0" for c in cells]
    return hex(int("".join(bits), 2))[2:].zfill(size * size // 4)


def _hamming(h1: str, h2: str) -> int:
    if not h1 or not h2 or len(h1) != len(h2):
        return len(h1) + len(h2)
    diff = 0
    for a, b in zip(h1, h2):
        diff += bin(int(a, 16) ^ int(b, 16)).count("1")
    return diff


def _visual_signature(samples: List[int], width: int, height: int, size: int = 16) -> List[float]:
    """生成更细的灰度缩略图签名，用于二次确认「真重复页」。

    旧逻辑只用 8x8 average-hash，书籍版心/留白相近时很容易把不同正文页归为一组。
    这里保留 hash 作为候选过滤，再用 16x16 灰度均值的平均绝对差确认，降低误报。
    """

    if width <= 0 or height <= 0 or not samples:
        return []
    block_w = max(1, width // size)
    block_h = max(1, height // size)
    cells: List[float] = []
    for by in range(size):
        for bx in range(size):
            x_start = bx * block_w
            y_start = by * block_h
            total = 0
            count = 0
            for y in range(y_start, min(y_start + block_h, height)):
                row = y * width
                for x in range(x_start, min(x_start + block_w, width)):
                    total += samples[row + x]
                    count += 1
            cells.append(total / count if count else 0.0)
    return cells


def _mean_abs_diff(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 255.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def _text_fingerprint(text: str) -> str:
    """抽取页面文本指纹；过短文本不参与重复页判断，避免页眉/页脚误判。"""

    if not text:
        return ""
    normalized = re.sub(r"\s+", "", text).translate(_FULLWIDTH_DIGITS).lower()
    normalized = re.sub(r"[\-—–·．\.•_]+", "", normalized)
    # 少量页眉/页脚、页码或章节标题不足以证明页面重复。
    if len(normalized) < 40:
        return ""
    return normalized


def _is_duplicate_page_candidate(a: Dict[str, object], b: Dict[str, object]) -> bool:
    """判断两页是否为疑似真重复页。

    判定策略：
    1. 空白页不进入重复页分组，交给空白页检测单独提示。
    2. 若两页都有足够文本层，要求文本指纹完全一致；仅版式相近不算重复。
    3. 若缺少文本层（扫描页），使用更严格的视觉阈值：8x8 hash 非常接近 + 16x16 灰度缩略图差异很小。
    """

    if a.get("is_blank") or b.get("is_blank"):
        return False

    text_a = str(a.get("text_fp") or "")
    text_b = str(b.get("text_fp") or "")
    hamming = _hamming(str(a.get("hash") or ""), str(b.get("hash") or ""))
    visual_diff = _mean_abs_diff(a.get("signature") or [], b.get("signature") or [])  # type: ignore[arg-type]

    if text_a and text_b:
        return text_a == text_b and hamming <= 8 and visual_diff <= 25.0
    if text_a or text_b:
        return False
    return hamming <= 2 and visual_diff <= 3.0


_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

# 覆盖常见页码写法，按优先级排序：越具体（包含明确关键字 / 分隔符）越靠前。
_PAGE_NUMBER_PATTERNS = (
    re.compile(r"^\s*第\s*([0-9]+)\s*页\s*$"),
    re.compile(r"^\s*[Pp](?:age|\.)\s*([0-9]+)\s*$"),
    re.compile(r"^\s*([0-9]+)\s*/\s*[0-9]+\s*$"),
    re.compile(r"^[\s\-—–·．\.•]*([0-9]+)[\s\-—–·．\.•]*$"),
)

# 用于在 OCR 后的段落中筛"疑似页码段落"：必须独立成段，且长度极短。
# 避免误把正文里出现的数字（年份 / 编号 / 列表标号）当成页码。
_STANDALONE_PAGE_HINT = re.compile(
    r"^[\s\-—–·．\.•\(\)（）\[\]【】]*"  # 可有的装饰前缀
    r"(?:第\s*[0-9]+\s*页|[Pp](?:age|\.)\s*[0-9]+|[0-9]+\s*/\s*[0-9]+|[0-9]+)"
    r"[\s\-—–·．\.•\(\)（）\[\]【】]*$"
)


def _extract_page_number(text: str) -> Optional[int]:
    if not text:
        return None
    text = text.translate(_FULLWIDTH_DIGITS)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # 真实页码通常出现在页眉前 3 行或页脚后 3 行；保留顺序去重。
    candidates: List[str] = []
    seen: set = set()
    for line in (*lines[:3], *lines[-3:]):
        if line in seen:
            continue
        seen.add(line)
        candidates.append(line)
    for line in candidates:
        for pat in _PAGE_NUMBER_PATTERNS:
            m = pat.match(line)
            if not m:
                continue
            try:
                return int(m.group(1))
            except ValueError:
                continue
    return None


def _detect_rotated(page: fitz.Page) -> Optional[int]:
    rotation = page.rotation or 0
    if rotation in (90, 180, 270):
        return rotation
    return None


def analyze_pdf(pdf_path: Path, config: PDFConfig) -> PDFQualityReport:
    report = PDFQualityReport(
        file_path=str(pdf_path),
        file_size_bytes=pdf_path.stat().st_size if pdf_path.exists() else 0,
    )
    if not pdf_path.exists():
        report.is_readable = False
        report.error = "PDF 文件不存在"
        return report

    try:
        doc = fitz.open(pdf_path)
    except Exception as exc:  # noqa: BLE001
        report.is_readable = False
        report.error = f"无法打开 PDF：{exc}"
        return report

    try:
        report.total_pages = doc.page_count
        page_signals: List[Dict[str, object]] = []
        sizes: List[Tuple[float, float]] = []
        extracted_numbers: List[Optional[int]] = []

        dpi = max(36, min(config.thumbnail_dpi, 96))

        for index in range(doc.page_count):
            page = doc.load_page(index)
            samples, width, height = _page_to_grayscale_samples(page, dpi)

            white_ratio = _white_pixel_ratio(samples)
            is_blank = white_ratio >= config.blank_pixel_ratio

            if config.detect_blur:
                if is_blank:
                    report.blank_pages.append(index + 1)
                else:
                    var = _laplacian_variance(samples, width, height)
                    if var < config.blur_threshold:
                        report.blurry_pages.append(index + 1)

            text = page.get_text("text") or ""
            if config.detect_duplicate_pages:
                page_signals.append(
                    {
                        "page": index + 1,
                        "hash": _phash(samples, width, height),
                        "signature": _visual_signature(samples, width, height),
                        "text_fp": _text_fingerprint(text),
                        "is_blank": is_blank,
                    }
                )

            if config.detect_rotation:
                rotation = _detect_rotated(page)
                if rotation is not None:
                    report.rotated_pages.append((index + 1, rotation))

            sizes.append((page.rect.width, page.rect.height))

            if not text.strip():
                report.no_text_pages.append(index + 1)
            extracted_numbers.append(_extract_page_number(text))

        if sizes:
            base_w, base_h = sizes[0]
            for i, (w, h) in enumerate(sizes, start=1):
                if base_w <= 0 or base_h <= 0:
                    continue
                if abs(w - base_w) / base_w > 0.1 or abs(h - base_h) / base_h > 0.1:
                    report.abnormal_size_pages.append(i)

        if config.detect_duplicate_pages and page_signals:
            groups: List[List[Dict[str, object]]] = []
            for signal in page_signals:
                if not signal.get("hash"):
                    continue
                matched_group: Optional[List[Dict[str, object]]] = None
                for group in groups:
                    # 与组内任一页面确认重复即可入组，避免 A≈B、B≈C 但 A 与 C 微小差异导致拆组。
                    if any(_is_duplicate_page_candidate(existing, signal) for existing in group):
                        matched_group = group
                        break
                if matched_group is None:
                    groups.append([signal])
                else:
                    matched_group.append(signal)
            for group in groups:
                pages = [int(item["page"]) for item in group]
                if len(pages) > 1:
                    report.duplicate_groups.append(pages)

        if config.detect_page_number_order:
            numbered = [(i + 1, n) for i, n in enumerate(extracted_numbers) if n is not None]
            anomalies: List[str] = []
            total = report.total_pages
            if not numbered:
                # 关键修复：原版在 numbered 为空时短路，导致「完全识别不到页码」反而判为正常。
                if total > 0 and len(report.no_text_pages) == total:
                    anomalies.append(
                        f"PDF 似为扫描件 / 图片版（{total} 页均无可提取文本层），"
                        "无法通过文本检测页码顺序，请人工核对，或对 PDF 先做 OCR 后再检测。"
                    )
                elif total > 0:
                    anomalies.append(
                        f"未能在 {total} 页中识别到任何页码（可能页码格式不常见、嵌在图片里或被裁掉），请人工核对。"
                    )
            else:
                previous_num: Optional[int] = None
                previous_page_idx: Optional[int] = None
                for page_idx, num in numbered:
                    if previous_num is not None:
                        if num <= previous_num:
                            anomalies.append(
                                f"第 {page_idx} 页提取页码 {num} 不大于上一已识别页（第 {previous_page_idx} 页 / 页码 {previous_num}），疑似乱序或重复"
                            )
                        elif num - previous_num > 1:
                            anomalies.append(
                                f"第 {previous_page_idx} → {page_idx} 页页码从 {previous_num} 跳到 {num}，疑似缺页"
                            )
                    previous_num = num
                    previous_page_idx = page_idx
                # 识别率低（少于一半）也提示
                if len(numbered) < max(3, total // 2):
                    anomalies.append(
                        f"仅 {len(numbered)} / {total} 页能识别到页码，识别率偏低，可能页码格式不常见或部分页无文本层，请人工核对。"
                    )
            report.page_number_issues.extend(anomalies)

        # 简单的裁剪异常预警：页面边缘有大量非白像素提示可能裁切不全
        if report.blank_pages:
            report.suggestions.append("存在疑似空白页，建议人工核对是否需要剔除。")
        if report.blurry_pages:
            report.suggestions.append("存在疑似模糊页，建议重新拍照该页。")
        if report.duplicate_groups:
            report.suggestions.append(
                "存在疑似重复页面分组（见下方说明），请肉眼对照；若内容不同可忽略。"
            )
        if report.rotated_pages:
            report.suggestions.append("存在旋转方向异常的页面，建议在 WPS 中纠正方向再转换。")
        if report.no_text_pages and len(report.no_text_pages) == report.total_pages:
            report.suggestions.append(
                "整份 PDF 无文本层（疑似扫描件），文本检测类的页码 / 重复 / 模糊检查可能不准；"
                "阿里云转换会做 OCR，请在生成结果后人工抽检关键页页码。"
            )
        elif report.no_text_pages:
            report.suggestions.append(
                f"有 {len(report.no_text_pages)} 页无文本层（疑似图片页），这些页的页码无法通过文本检测，请人工抽检。"
            )
    finally:
        doc.close()

    return report


def format_duplicate_groups_detail(groups: List[List[int]], thumbnail_dpi: int = 72) -> str:
    """生成面向用户的「疑似重复页」分组说明。"""

    if not groups:
        return ""

    lines = [
        "【判断原理】",
        f"先将 PDF 每一页缩成约 {thumbnail_dpi} DPI 的灰度图，再综合文本指纹与视觉指纹判断：",
        "- 有可提取文本层时：必须满足正文文本指纹一致，同时页面视觉也足够接近；",
        "- 扫描图片页无文本层时：要求灰度缩略图几乎一致，避免只因版心/留白相似就误报。",
        "该结果表示「疑似同一页被重复放入 PDF」，仍建议人工打开页码对照确认。",
        "",
        "【分组结果】",
    ]
    for gi, pages in enumerate(groups, start=1):
        rep = pages[0]
        others = pages[1:]
        lines.append(f"组 {gi}：PDF 第 {', '.join(str(p) for p in pages)} 页（共 {len(pages)} 页）")
        if others:
            lines.append(
                f"  · 以第 {rep} 页为参照；第 {', '.join(str(p) for p in others)} 页"
                f" 与它的正文/图像特征高度一致，故并入同组。"
            )
        non_adjacent = [
            f"第 {pages[i]} 页与第 {pages[i + 1]} 页之间隔着其他页"
            for i in range(len(pages) - 1)
            if pages[i + 1] - pages[i] > 1
        ]
        if non_adjacent:
            lines.append(
                f"  · 说明：{'；'.join(non_adjacent)}。非连续页也可能是重复扫描，"
                f"请重点打开 PDF 对照。"
            )
    lines.extend(
        [
            "",
            "【建议】请打开 PDF 对照上述页码；若内容不同，可忽略本提示。",
        ]
    )
    return "\n".join(lines)


def render_quality_report_markdown(report: PDFQualityReport) -> str:
    lines: List[str] = []
    lines.append("# PDF 质检报告")
    lines.append("")
    lines.append(f"- 文件：`{report.file_path}`")
    lines.append(f"- 文件大小：{report.file_size_bytes} bytes")
    lines.append(f"- 总页数：{report.total_pages}")
    if not report.is_readable:
        lines.append(f"- 是否可读：否（{report.error}）")
        return "\n".join(lines)

    lines.append(f"- 是否可读：是")
    lines.append("")
    lines.append("## 检测结果")
    lines.append("")
    lines.append(f"- 疑似空白页：{_format_pages(report.blank_pages)}")
    lines.append(f"- 疑似模糊页：{_format_pages(report.blurry_pages)}")
    if report.duplicate_groups:
        lines.append("- 疑似重复页：")
        lines.append("")
        lines.append(format_duplicate_groups_detail(report.duplicate_groups))
    else:
        lines.append("- 疑似重复页：无")
    if report.rotated_pages:
        rotated_text = ", ".join(f"第{p}页({deg}°)" for p, deg in report.rotated_pages)
        lines.append(f"- 疑似倒置/旋转页：{rotated_text}")
    else:
        lines.append("- 疑似倒置/旋转页：无")
    lines.append(f"- 页面尺寸异常：{_format_pages(report.abnormal_size_pages)}")
    lines.append(f"- 无文本层页（扫描件 / 图片页）：{_format_pages(report.no_text_pages)}")
    if report.page_number_issues:
        lines.append("- 页码顺序异常：")
        for note in report.page_number_issues:
            lines.append(f"  - {note}")
    else:
        lines.append("- 页码顺序异常：无")
    lines.append("")

    if report.suggestions:
        lines.append("## 建议人工检查")
        lines.append("")
        for tip in report.suggestions:
            lines.append(f"- {tip}")

    return "\n".join(lines)


def _format_pages(pages: List[int]) -> str:
    if not pages:
        return "无"
    return ", ".join(str(p) for p in pages)


@dataclass
class PageNumberCheckResult:
    """OCR 后从 docx 段落里再次检测页码顺序的结果。"""

    detected: List[Tuple[int, int]] = field(default_factory=list)
    """(段落序号, 识别到的页码) 列表。段落序号 1-based。"""

    anomalies: List[str] = field(default_factory=list)
    total_pdf_pages: Optional[int] = None
    total_paragraphs: int = 0


def _looks_like_page_number_paragraph(text: str) -> Optional[int]:
    """对单段段落判断是否是「页码段落」：必须很短 + 整段就是页码。"""

    if not text:
        return None
    s = text.strip().translate(_FULLWIDTH_DIGITS)
    # 页码段落通常 ≤ 12 个字符。再长基本是正文里包含的数字，容易误判。
    if len(s) > 12:
        return None
    if not _STANDALONE_PAGE_HINT.match(s):
        return None
    return _extract_page_number(s)


def analyze_paragraph_page_numbers(
    paragraphs: List[str],
    total_pdf_pages: Optional[int] = None,
) -> PageNumberCheckResult:
    """在 OCR 后的 docx 段落里识别页码并检查顺序。

    设计取舍：
    - 只把"整段都是页码"的段落当候选，避免正文里数字（年份 / 编号）误判。
    - 检测「单调递增」「跳号缺页」「识别率」三类问题。
    - 不阻塞流水线；OCR 偶尔会把 8 认成 B、l 认成 1，硬卡住反而骚扰用户。
    """

    result = PageNumberCheckResult(
        total_pdf_pages=total_pdf_pages,
        total_paragraphs=len(paragraphs),
    )
    for idx, para in enumerate(paragraphs, start=1):
        num = _looks_like_page_number_paragraph(para)
        if num is not None:
            result.detected.append((idx, num))

    if not result.detected:
        if total_pdf_pages and total_pdf_pages > 0:
            result.anomalies.append(
                f"在 {len(paragraphs)} 段 OCR 文本中未识别到任何独立的页码段落（PDF 共 {total_pdf_pages} 页）。"
                "可能阿里云转换时把页眉页脚合并进了正文，或 OCR 未识别出页码，请人工抽检。"
            )
        return result

    previous_num: Optional[int] = None
    previous_para_idx: Optional[int] = None
    for para_idx, num in result.detected:
        if previous_num is not None:
            if num <= previous_num:
                result.anomalies.append(
                    f"段落 {para_idx} 识别页码 {num} 不大于上一已识别页码 {previous_num}"
                    f"（在段落 {previous_para_idx}），疑似乱序、重复或 OCR 误识。"
                )
            elif num - previous_num > 1:
                result.anomalies.append(
                    f"段落 {previous_para_idx} → {para_idx} 页码从 {previous_num} 跳到 {num}，"
                    f"中间缺少 {num - previous_num - 1} 个页码，疑似缺页或页码被 OCR 漏掉。"
                )
        previous_num = num
        previous_para_idx = para_idx

    if total_pdf_pages and total_pdf_pages > 0:
        # OCR 后理想情况是「每页一个页码」，识别率 < 50% 视为偏低。
        # 但若识别数已 ≥ 总页数，说明覆盖足够，不再报"偏低"。
        threshold = max(3, total_pdf_pages // 2)
        if len(result.detected) < threshold and len(result.detected) < total_pdf_pages:
            result.anomalies.append(
                f"仅识别到 {len(result.detected)} 个页码段落，PDF 共 {total_pdf_pages} 页，"
                "识别率偏低，可能部分页页码未 OCR 出来，请人工抽检。"
            )
        # 首/末页码与 PDF 总页数是否吻合（仅作提示，不一定从 1 开始）
        first_num = result.detected[0][1]
        last_num = result.detected[-1][1]
        if last_num - first_num + 1 > total_pdf_pages + 2:
            result.anomalies.append(
                f"首末页码跨度 {first_num} → {last_num} 超过 PDF 总页数 {total_pdf_pages}，"
                "可能存在 OCR 误识或页面顺序错乱。"
            )

    return result


def render_page_number_check_markdown(result: PageNumberCheckResult) -> str:
    """把 OCR 后页码检测结果渲染成 markdown 片段，可追加到 pdf_quality_report.md。"""

    lines: List[str] = []
    lines.append("## OCR 后页码顺序检测")
    lines.append("")
    if result.total_pdf_pages is not None:
        lines.append(f"- PDF 总页数：{result.total_pdf_pages}")
    lines.append(f"- 扫描的段落数：{result.total_paragraphs}")
    lines.append(f"- 识别到的页码段落数：{len(result.detected)}")
    if result.detected:
        preview = ", ".join(f"段{p}→{n}" for p, n in result.detected[:10])
        if len(result.detected) > 10:
            preview += f" …（共 {len(result.detected)} 项）"
        lines.append(f"- 识别样例：{preview}")
    if result.anomalies:
        lines.append("- 检测发现的问题：")
        for note in result.anomalies:
            lines.append(f"  - {note}")
    else:
        lines.append("- 检测结论：未发现页码顺序异常 ✓")
    lines.append("")
    return "\n".join(lines)
