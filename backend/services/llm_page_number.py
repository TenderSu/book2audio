"""调用视觉大模型识别 PDF 每页的页码。

实现走 OpenAI 兼容 chat.completions 接口，因此可对接：
- 阿里云 DashScope（base_url 见官方文档）
- OneAPI / 自建网关
- 任意兼容 OpenAI Vision 的服务

设计取舍：
- 仅对扫描件 / 图片型 PDF 启用（普通可读 PDF 用文本提取更便宜更准）。
- 默认把整页降采样后送给模型（页码位置在不同书里差异极大：页顶 / 页脚 /
  四角都有，硬裁某一区域会漏识。代价是 token 量上升，但页码识别是一次性的
  低频任务，可接受）。
- 单页一次调用，prompt 强约束「只输出阿拉伯数字 or NONE」便于解析。
- 并发执行 + 单页失败容错，整体超时由调用方控制。
"""

from __future__ import annotations

import base64
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import fitz  # PyMuPDF

from ..config import LLMConfig
from ..utils import get_logger

LOGGER = get_logger(__name__)


@dataclass
class LLMPageNumberResult:
    """大模型识别结果汇总。`detected[i]` 对应 PDF 第 i+1 页（1-based）。"""

    detected: List[Optional[int]] = field(default_factory=list)
    raw_responses: List[Optional[str]] = field(default_factory=list)
    failed_pages: List[int] = field(default_factory=list)
    anomalies: List[str] = field(default_factory=list)
    model_name: str = ""
    base_url: str = ""
    elapsed_seconds: float = 0.0


class LLMPageNumberError(RuntimeError):
    """大模型调用本身的致命错误（如未配置 / SDK 缺失 / 模型不支持图片）。"""


_PROMPT = (
    "这是一本扫描书中的一页。请只识别这一页上印刷的【页码】数字，"
    "页码通常位于页面的顶部、底部或角落（左上 / 右上 / 左下 / 右下）。"
    "只输出页码本身的阿拉伯数字，不要任何解释、引号、单位、标点。"
    "如果是罗马数字（如 iv、xii），请转换为阿拉伯数字后输出。"
    "如果整页确实找不到任何页码，只输出大写英文 NONE。"
)

_NUMBER_RE = re.compile(r"\d+")


def _render_page_image(page: fitz.Page, cfg: LLMConfig) -> bytes:
    """根据 cfg.image_region 渲染 PDF 单页为 PNG bytes。

    支持的 region：
      - full              : 整页（默认）
      - footer            : 页底 footer_ratio 比例
      - header            : 页顶 header_ratio 比例
      - header_and_footer : 顶部 + 底部拼接（中间正文裁掉）
    """

    rect = page.rect
    if rect.height <= 0 or rect.width <= 0:
        return b""
    scale = max(cfg.render_dpi, 36) / 72.0
    matrix = fitz.Matrix(scale, scale)
    region = (cfg.image_region or "full").lower().strip()

    def _clip_top(ratio: float) -> fitz.Rect:
        h = max(40.0, rect.height * ratio)
        return fitz.Rect(rect.x0, rect.y0, rect.x1, min(rect.y1, rect.y0 + h))

    def _clip_bottom(ratio: float) -> fitz.Rect:
        h = max(40.0, rect.height * ratio)
        return fitz.Rect(rect.x0, max(rect.y0, rect.y1 - h), rect.x1, rect.y1)

    if region == "footer":
        pix = page.get_pixmap(matrix=matrix, clip=_clip_bottom(cfg.footer_ratio), alpha=False)
        return pix.tobytes("png")
    if region == "header":
        pix = page.get_pixmap(matrix=matrix, clip=_clip_top(cfg.header_ratio), alpha=False)
        return pix.tobytes("png")
    if region == "header_and_footer":
        # 渲染顶 / 底两块，竖向拼接，中间留 4px 黑分隔线避免模型把两块当连续区域读
        top_pix = page.get_pixmap(matrix=matrix, clip=_clip_top(cfg.header_ratio), alpha=False)
        bot_pix = page.get_pixmap(matrix=matrix, clip=_clip_bottom(cfg.footer_ratio), alpha=False)
        # 使用 PyMuPDF 的拼接：用一个新画布
        width = max(top_pix.width, bot_pix.width)
        sep = 4
        total_h = top_pix.height + sep + bot_pix.height
        combined = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, width, total_h))
        combined.clear_with(0)  # 黑色分隔条
        # 把 top 贴到上方
        top_pix.set_origin(0, 0)
        combined.copy(top_pix, top_pix.irect)
        # 把 bot 贴到下方
        bot_pix.set_origin(0, top_pix.height + sep)
        combined.copy(bot_pix, fitz.IRect(0, top_pix.height + sep, bot_pix.width, total_h))
        return combined.tobytes("png")

    # default: full
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    return pix.tobytes("png")


# 兼容旧函数名（早期测试脚本可能在用）
def _render_footer_png(page: fitz.Page, ratio: float, dpi: int = 150) -> bytes:
    cfg = LLMConfig(image_region="footer", footer_ratio=ratio, render_dpi=dpi)
    return _render_page_image(page, cfg)


def _parse_response_text(text: str) -> Optional[int]:
    if not text:
        return None
    upper = text.strip().upper()
    if upper.startswith("NONE") or upper == "无":
        return None
    m = _NUMBER_RE.search(text)
    if not m:
        return None
    try:
        value = int(m.group(0))
    except ValueError:
        return None
    # 真实页码不会过大；裁掉显然非页码的长数字（如年份、ISBN 片段）
    if value <= 0 or value > 9999:
        return None
    return value


def _build_client(cfg: LLMConfig):
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover
        raise LLMPageNumberError(
            "未安装 openai 包，请先执行 pip install 'openai>=1.30.0'"
        ) from exc
    return OpenAI(
        api_key=cfg.api_key,
        base_url=cfg.api_base_url,
        timeout=cfg.request_timeout,
    )


def _call_vision_once(client, model: str, image_bytes: bytes, timeout: int) -> str:
    """对单张图片调一次 chat.completions。返回模型 raw 文本。"""

    b64 = base64.b64encode(image_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"
    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _PROMPT},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        temperature=0,
        max_tokens=20,
        timeout=timeout,
    )
    choices = getattr(response, "choices", None) or []
    if not choices:
        raise LLMPageNumberError(f"模型返回 choices 为空：{response}")
    msg = choices[0].message
    content = getattr(msg, "content", None)
    if isinstance(content, str):
        return content.strip()
    # 兼容 content 是 list[dict] 的实现
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    return ""


def detect_page_numbers_via_llm(
    pdf_path: Path,
    cfg: LLMConfig,
) -> LLMPageNumberResult:
    """对整本 PDF 用视觉大模型逐页识别页码（仅渲染页底区域）。"""

    result = LLMPageNumberResult(
        model_name=cfg.vision_model,
        base_url=cfg.api_base_url,
    )
    if not cfg.api_key:
        raise LLMPageNumberError(
            "未配置大模型 API Key（DASHSCOPE_API_KEY / DASH_API_KEY / OPENAI_API_KEY），"
            "无法调用大模型识别页码。"
        )
    if not cfg.api_base_url:
        raise LLMPageNumberError("未配置大模型 base_url。")

    client = _build_client(cfg)
    started = time.time()
    doc = fitz.open(pdf_path)
    try:
        total = doc.page_count
        result.detected = [None] * total
        result.raw_responses = [None] * total

        # 一次性渲染好每页待识别区域（fitz Document 不是线程安全的）
        images: List[Optional[bytes]] = []
        for idx in range(total):
            page = doc.load_page(idx)
            png = _render_page_image(page, cfg)
            images.append(png if png else None)
    finally:
        doc.close()

    def task(idx: int) -> Tuple[int, Optional[int], Optional[str], Optional[str]]:
        img = images[idx]
        if not img:
            return idx, None, None, "页面渲染为空"
        max_attempts = 1 + max(0, getattr(cfg, "retries_per_page", 0))
        last_err: Optional[str] = None
        for attempt in range(1, max_attempts + 1):
            try:
                raw = _call_vision_once(
                    client, cfg.vision_model, img, cfg.request_timeout
                )
                num = _parse_response_text(raw)
                return idx, num, raw, None
            except LLMPageNumberError as exc:
                last_err = str(exc)
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
            if attempt < max_attempts:
                LOGGER.warning(
                    "第 %d 页大模型识别第 %d 次失败，重试：%s",
                    idx + 1, attempt, last_err,
                )
        return idx, None, None, last_err

    workers = max(1, min(cfg.concurrency, max(1, len(images))))
    first_call_error: Optional[str] = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(task, i) for i in range(len(images))]
        for fut in as_completed(futures):
            idx, num, raw, err = fut.result()
            result.detected[idx] = num
            result.raw_responses[idx] = raw
            if num is None:
                result.failed_pages.append(idx + 1)
            if err and first_call_error is None:
                first_call_error = err
            if err:
                LOGGER.warning("第 %d 页大模型识别失败：%s", idx + 1, err)

    # 全员失败时把第一个错误抛出来，方便用户快速定位（多半是 base_url / model 不对）
    if first_call_error and all(n is None for n in result.detected):
        raise LLMPageNumberError(
            f"AI 对全部 {len(result.detected)} 页都识别失败。"
            f"首个错误：{first_call_error}。"
            "请检查 .env 中的 API Key、接口地址与视觉模型配置是否正确。"
        )

    _analyze_sequence(result)
    result.elapsed_seconds = round(time.time() - started, 2)
    return result


def _analyze_sequence(result: LLMPageNumberResult) -> None:
    """基于 result.detected 检查单调 / 跳号 / 识别率。"""

    numbered: List[Tuple[int, int]] = [
        (i + 1, n) for i, n in enumerate(result.detected) if n is not None
    ]
    total = len(result.detected)

    if not numbered:
        result.anomalies.append(
            f"大模型在全部 {total} 页中均未识别到页码：可能 PDF 本身确实没有印页码，"
            "或扫描图像质量过差。"
        )
        return

    prev_num: Optional[int] = None
    prev_page: Optional[int] = None
    for page_idx, num in numbered:
        if prev_num is not None:
            if num <= prev_num:
                result.anomalies.append(
                    f"第 {page_idx} 页识别页码 {num} ≤ 上一已识别页（第 {prev_page} 页 / 页码 {prev_num}），"
                    "疑似乱序、重复或大模型误识。"
                )
            elif num - prev_num > 1:
                result.anomalies.append(
                    f"第 {prev_page} → {page_idx} 页页码从 {prev_num} 跳到 {num}，"
                    f"中间缺少 {num - prev_num - 1} 个页码，疑似缺页。"
                )
        prev_num = num
        prev_page = page_idx

    if total > 0 and len(numbered) < max(3, total // 2) and len(numbered) < total:
        result.anomalies.append(
            f"仅 {len(numbered)} / {total} 页大模型成功识别出页码，识别率偏低，请人工抽检。"
        )


def render_llm_page_number_markdown(result: LLMPageNumberResult) -> str:
    """把大模型识别结果渲染为 markdown 片段，追加到 pdf_quality_report.md。"""

    lines: List[str] = []
    lines.append(f"## 大模型页码识别（{result.model_name}）")
    lines.append("")
    total = len(result.detected)
    valid = sum(1 for n in result.detected if n is not None)
    lines.append(f"- 模型：{result.model_name}")
    if result.base_url:
        lines.append(f"- 接口：{result.base_url}")
    lines.append(f"- 总页数：{total}")
    lines.append(f"- 识别成功页数：{valid}")
    lines.append(f"- 耗时：{result.elapsed_seconds} 秒")
    if result.failed_pages:
        preview = ", ".join(str(p) for p in result.failed_pages[:20])
        if len(result.failed_pages) > 20:
            preview += f" …（共 {len(result.failed_pages)} 页）"
        lines.append(f"- 未识别到页码的页：{preview}")
    lines.append("- 逐页识别结果：")
    for i, num in enumerate(result.detected, start=1):
        shown = str(num) if num is not None else "?"
        lines.append(f"  - 第 {i} 页 → {shown}")
    if result.anomalies:
        lines.append("- 检测发现的问题：")
        for note in result.anomalies:
            lines.append(f"  - {note}")
    else:
        lines.append("- 检测结论：页码顺序未发现异常 ✓")
    lines.append("")
    return "\n".join(lines)
