"""运行报告与最终报告。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from ..models import BookMetadata, ChapterInfo
from ..utils import ensure_dir, get_logger

LOGGER = get_logger(__name__)


@dataclass
class RunReport:
    started_at: datetime = field(default_factory=datetime.now)
    finished_at: Optional[datetime] = None
    status: str = "running"
    aliyun_task_ids: List[str] = field(default_factory=list)
    pdf_split_parts: int = 0
    artifacts: Dict[str, str] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    retries: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def render_run_report(book: BookMetadata, run: RunReport) -> str:
    finished = run.finished_at.strftime("%Y-%m-%d %H:%M:%S") if run.finished_at else "—"
    lines: List[str] = [
        "# 运行报告",
        "",
        f"- 书名：{book.title}",
        f"- 作者：{book.author or '未填写'}",
        f"- 书籍 ID：{book.book_id}",
        f"- 开始时间：{run.started_at.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 结束时间：{finished}",
        f"- 处理状态：{run.status}",
        f"- 阿里云 task_id：{', '.join(run.aliyun_task_ids) if run.aliyun_task_ids else '无'}",
        f"- 是否拆分 PDF：{'是' if run.pdf_split_parts > 1 else '否'}（{run.pdf_split_parts} 个分片）",
    ]
    lines.append("")
    lines.append("## 输出文件清单")
    if run.artifacts:
        for name, rel_path in run.artifacts.items():
            lines.append(f"- {name}: `{rel_path}`")
    else:
        lines.append("- 暂无")

    if run.errors:
        lines.append("")
        lines.append("## 错误记录")
        for e in run.errors:
            lines.append(f"- {e}")
    if run.retries:
        lines.append("")
        lines.append("## 重试记录")
        for r in run.retries:
            lines.append(f"- {r}")
    if run.notes:
        lines.append("")
        lines.append("## 备注")
        for n in run.notes:
            lines.append(f"- {n}")
    return "\n".join(lines)


def render_final_report(
    book: BookMetadata,
    chapters: Iterable[ChapterInfo],
    epub_ok: bool,
    audio_ok_count: int,
    audio_fail_count: int,
    run: RunReport,
) -> str:
    chapters_list = list(chapters)
    audio_total = len(chapters_list)
    lines: List[str] = [
        "# 最终处理报告",
        "",
        f"- 书名：{book.title}",
        f"- 作者：{book.author or '未填写'}",
        f"- 书籍 ID：{book.book_id}",
        f"- 处理结论：{'成功' if run.status == 'done' else run.status}",
        "",
        "## 输出概览",
        f"- EPUB 是否生成：{'是' if epub_ok else '否'}",
        f"- MP3 章节数：{audio_ok_count}/{audio_total}（失败 {audio_fail_count}）",
        f"- 总章节：{audio_total}",
    ]
    if book.artifacts:
        lines.append("")
        lines.append("## 输出文件路径")
        for name, rel in book.artifacts.items():
            lines.append(f"- {name}: `{rel}`")
    if run.notes:
        lines.append("")
        lines.append("## 需要人工确认的问题")
        for note in run.notes:
            lines.append(f"- {note}")
    return "\n".join(lines)


def write_report(text: str, target: Path) -> Path:
    ensure_dir(target.parent)
    target.write_text(text, encoding="utf-8")
    return target
