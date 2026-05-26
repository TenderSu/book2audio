"""使用 Edge TTS 为章节生成 MP3。"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence

import edge_tts

from ..config import TTSConfig
from ..utils import ensure_dir, get_logger
from .chapter_splitter import Chapter

LOGGER = get_logger(__name__)


@dataclass
class ChapterAudioResult:
    chapter_index: int
    chapter_title: str
    audio_path: Optional[Path]
    success: bool
    error: Optional[str] = None
    char_count: int = 0


def _segment_text(text: str, max_chars: int) -> List[str]:
    """将长文本按句子断点切成段，每段长度 <= max_chars。"""

    if not text:
        return []
    text = re.sub(r"\s+\n", "\n", text)
    sentences = re.split(r"(?<=[。！？!?；;\n])", text)
    segments: List[str] = []
    buffer = ""
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        candidate = buffer + sentence
        if len(candidate) <= max_chars:
            buffer = candidate
        else:
            if buffer:
                segments.append(buffer)
            if len(sentence) <= max_chars:
                buffer = sentence
            else:
                for i in range(0, len(sentence), max_chars):
                    segments.append(sentence[i : i + max_chars])
                buffer = ""
    if buffer:
        segments.append(buffer)
    return segments


async def _synthesize_segment(
    text: str,
    voice: str,
    rate: str,
    volume: str,
    output_path: Path,
) -> None:
    communicate = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate=rate,
        volume=volume,
    )
    await communicate.save(str(output_path))


def _merge_mp3(parts: Sequence[Path], target: Path) -> Path:
    """简单 MP3 拼接：直接 byte concat（适用于同源 Edge TTS 输出）。"""

    ensure_dir(target.parent)
    with target.open("wb") as out:
        for part in parts:
            with part.open("rb") as fh:
                out.write(fh.read())
    return target


async def _process_chapter(
    chapter: Chapter,
    target_dir: Path,
    temp_dir: Path,
    cfg: TTSConfig,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    total: int = 1,
) -> ChapterAudioResult:
    if progress_callback is not None:
        progress_callback(chapter.index, total, f"开始合成：{chapter.title}")

    body = chapter.body.strip()
    if not body:
        return ChapterAudioResult(
            chapter_index=chapter.index,
            chapter_title=chapter.title,
            audio_path=None,
            success=False,
            error="章节内容为空",
        )

    segments = _segment_text(body, cfg.max_chars_per_segment)
    chapter_temp = temp_dir / f"chapter_{chapter.index:03d}"
    ensure_dir(chapter_temp)
    part_paths: List[Path] = []

    try:
        for i, segment in enumerate(segments, start=1):
            part_path = chapter_temp / f"part_{i:04d}.mp3"
            await _synthesize_segment(
                segment,
                voice=cfg.voice,
                rate=cfg.rate,
                volume=cfg.volume,
                output_path=part_path,
            )
            part_paths.append(part_path)

        target_name = f"{chapter.index:03d}_{_safe_audio_name(chapter.title)}.mp3"
        target_path = target_dir / target_name
        if len(part_paths) == 1:
            target_path.write_bytes(part_paths[0].read_bytes())
        else:
            _merge_mp3(part_paths, target_path)

        if progress_callback is not None:
            progress_callback(chapter.index, total, f"完成：{chapter.title}")

        return ChapterAudioResult(
            chapter_index=chapter.index,
            chapter_title=chapter.title,
            audio_path=target_path,
            success=True,
            char_count=len(body),
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("章节 %s 生成音频失败", chapter.title)
        return ChapterAudioResult(
            chapter_index=chapter.index,
            chapter_title=chapter.title,
            audio_path=None,
            success=False,
            error=str(exc),
        )
    finally:
        for part in part_paths:
            part.unlink(missing_ok=True)
        try:
            chapter_temp.rmdir()
        except OSError:
            pass


_INVALID_CHARS = re.compile(r"[\\/:*?\"<>|\s]+")


def _safe_audio_name(text: str) -> str:
    cleaned = _INVALID_CHARS.sub("_", text.strip())
    cleaned = cleaned.strip("_")
    return cleaned[:40] or "chapter"


async def synthesize_chapters_async(
    chapters: Sequence[Chapter],
    target_dir: Path,
    temp_dir: Path,
    cfg: TTSConfig,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> List[ChapterAudioResult]:
    ensure_dir(target_dir)
    ensure_dir(temp_dir)

    concurrency = max(1, int(cfg.concurrency))
    semaphore = asyncio.Semaphore(concurrency)
    total = len(chapters)

    async def runner(chapter: Chapter) -> ChapterAudioResult:
        async with semaphore:
            return await _process_chapter(
                chapter, target_dir, temp_dir, cfg, progress_callback, total
            )

    return await asyncio.gather(*(runner(ch) for ch in chapters))


def synthesize_chapters(
    chapters: Sequence[Chapter],
    target_dir: Path,
    temp_dir: Path,
    cfg: TTSConfig,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> List[ChapterAudioResult]:
    """同步包装，适用于命令行/流水线调用。"""

    return asyncio.run(
        synthesize_chapters_async(chapters, target_dir, temp_dir, cfg, progress_callback)
    )


async def list_voices() -> List[dict]:
    """列出 Edge TTS 支持的中文音色，便于前端选择。"""

    voices = await edge_tts.list_voices()
    return [
        {
            "short_name": v["ShortName"],
            "gender": v.get("Gender"),
            "locale": v.get("Locale"),
            "friendly_name": v.get("FriendlyName"),
        }
        for v in voices
        if str(v.get("Locale", "")).startswith("zh-")
    ]
