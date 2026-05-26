"""书籍处理主流程：质检 → 阿里云转换 → 文本清洗 → 章节切分 → EPUB → TTS → 打包。"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .config import AppConfig, get_config
from .models import BookMetadata, BookStatus, ChapterInfo
from .services import (
    aliyun_docmind,
    chapter_splitter,
    docx_extract,
    epub_generator,
    llm_page_number,
    packager,
    pdf_quality,
    pdf_split,
    reporter,
    text_cleaning,
    tts,
)
from .services.reporter import RunReport
from .state import (
    add_artifact,
    add_issue,
    book_dir,
    load_metadata,
    replace_issues,
    save_metadata,
    set_status,
    update_chapter_audio,
    update_chapters,
)
from .utils import ensure_dir, get_logger

LOGGER = get_logger(__name__)


class PipelineError(RuntimeError):
    pass


def _set_progress(book_id: str, status: BookStatus, progress: float, message: str) -> None:
    set_status(book_id, status=status, progress=progress, message=message)


def _ensure_book_dirs(book_id: str) -> dict:
    base = book_dir(book_id)
    layout = {
        "base": base,
        "source": base / "source",
        "split": base / "source" / "split_parts",
        "aliyun": base / "aliyun",
        "aliyun_parts": base / "aliyun" / "parts",
        "text": base / "text",
        "chapters": base / "text" / "chapters",
        "ebook": base / "ebook",
        "audio": base / "audio",
        "reports": base / "reports",
        "tmp": base / "tmp",
    }
    for path in layout.values():
        ensure_dir(path)
    return layout


def run_pipeline(book_id: str, app_config: Optional[AppConfig] = None) -> BookMetadata:
    """运行完整流水线，更新 metadata.json 与各阶段产物。"""

    cfg = app_config or get_config()
    book = load_metadata(book_id)
    layout = _ensure_book_dirs(book_id)
    run = RunReport(started_at=datetime.now())

    # 重新跑时清空旧的问题列表，避免与本次结果混淆
    replace_issues(book_id, [])

    if not book.source_pdf:
        raise PipelineError("尚未上传 PDF，无法启动处理")

    pdf_path = layout["base"] / book.source_pdf
    if not pdf_path.exists():
        raise PipelineError(f"找不到 PDF 源文件：{pdf_path}")

    try:
        _set_progress(book_id, BookStatus.QUALITY_CHECK, 5, "PDF 质检中")
        quality_report = pdf_quality.analyze_pdf(pdf_path, cfg.pdf)
        report_md = pdf_quality.render_quality_report_markdown(quality_report)
        report_path = layout["reports"] / "pdf_quality_report.md"
        report_path.write_text(report_md, encoding="utf-8")
        add_artifact(book_id, "pdf_quality_report", report_path)
        if not quality_report.is_readable:
            raise PipelineError(f"PDF 不可读：{quality_report.error}")

        # 把 PDF 质检发现的关键问题落到 metadata.issues（前端「问题报告」页读它）
        if quality_report.blank_pages:
            add_issue(
                book_id,
                level="warning",
                stage="quality_check",
                message=f"PDF 存在 {len(quality_report.blank_pages)} 页疑似空白页",
                detail=f"页码：{', '.join(str(p) for p in quality_report.blank_pages)}",
            )
        if quality_report.blurry_pages:
            add_issue(
                book_id,
                level="warning",
                stage="quality_check",
                message=f"PDF 存在 {len(quality_report.blurry_pages)} 页疑似模糊页",
                detail=f"页码：{', '.join(str(p) for p in quality_report.blurry_pages)}",
            )
        if quality_report.duplicate_groups:
            add_issue(
                book_id,
                level="warning",
                stage="quality_check",
                message=(
                    f"PDF 有 {len(quality_report.duplicate_groups)} 组版式相似的页面"
                    "（缩略图算法，不等于扫重复了）"
                ),
                detail=pdf_quality.format_duplicate_groups_detail(
                    quality_report.duplicate_groups,
                    thumbnail_dpi=cfg.pdf.thumbnail_dpi,
                ),
            )
        if quality_report.rotated_pages:
            rotated_text = ", ".join(
                f"第{p}页({deg}°)" for p, deg in quality_report.rotated_pages
            )
            add_issue(
                book_id,
                level="warning",
                stage="quality_check",
                message=f"PDF 存在 {len(quality_report.rotated_pages)} 页旋转方向异常",
                detail=rotated_text,
            )
        if quality_report.abnormal_size_pages:
            add_issue(
                book_id,
                level="info",
                stage="quality_check",
                message=f"PDF 存在 {len(quality_report.abnormal_size_pages)} 页尺寸异常",
                detail=f"页码：{', '.join(str(p) for p in quality_report.abnormal_size_pages)}",
            )
        if quality_report.no_text_pages:
            if len(quality_report.no_text_pages) == quality_report.total_pages:
                add_issue(
                    book_id,
                    level="info",
                    stage="quality_check",
                    message=f"整份 PDF 共 {quality_report.total_pages} 页均为扫描件 / 图片，无文本层",
                    detail="AI 转换会做 OCR；若启用了 AI 页码识别，结果见下方报告。",
                )
            else:
                add_issue(
                    book_id,
                    level="info",
                    stage="quality_check",
                    message=f"{len(quality_report.no_text_pages)} 页无文本层（疑似图片页）",
                    detail=f"页码：{', '.join(str(p) for p in quality_report.no_text_pages)}",
                )

        book = load_metadata(book_id)
        book.pdf_pages = quality_report.total_pages
        save_metadata(book)

        # 扫描件 / 图片型 PDF：质检阶段拿不到文字，调 Qwen-VL 识别每页页码
        is_fully_scanned = (
            quality_report.total_pages > 0
            and len(quality_report.no_text_pages) == quality_report.total_pages
        )
        llm_should_run = (
            cfg.llm.page_number_enabled
            and cfg.llm.api_key
            and (is_fully_scanned or not cfg.llm.only_for_scanned)
        )
        if cfg.llm.page_number_enabled and not cfg.llm.api_key and is_fully_scanned:
            note = "检测到扫描件，但未配置 AI API Key，跳过 AI 页码识别。"
            run.notes.append(note)
            add_issue(
                book_id,
                level="info",
                stage="quality_check",
                message=note,
                detail="请在 .env 中配置 API Key 与 AI 相关环境变量。",
            )
            LOGGER.warning(note)
        if llm_should_run:
            _set_progress(
                book_id,
                BookStatus.QUALITY_CHECK,
                8,
                "AI 正在识别每页页码",
            )
            try:
                llm_result = llm_page_number.detect_page_numbers_via_llm(pdf_path, cfg.llm)
                llm_md = llm_page_number.render_llm_page_number_markdown(llm_result)
                existing = report_path.read_text(encoding="utf-8") if report_path.exists() else report_md
                report_path.write_text(existing.rstrip() + "\n\n" + llm_md, encoding="utf-8")
                if llm_result.anomalies:
                    summary = (
                        f"AI 页码识别发现 {len(llm_result.anomalies)} 个问题"
                        f"（成功识别 {sum(1 for n in llm_result.detected if n is not None)} / "
                        f"{len(llm_result.detected)} 页）"
                    )
                    run.notes.append(summary + "，详见 pdf_quality_report.md。")
                    add_issue(
                        book_id,
                        level="warning",
                        stage="quality_check",
                        message=summary,
                        detail="\n".join(llm_result.anomalies),
                    )
                    LOGGER.warning("书籍 %s：%s", book_id, summary)
                else:
                    LOGGER.info(
                        "书籍 %s：大模型识别 %d 页页码顺序正常",
                        book_id,
                        sum(1 for n in llm_result.detected if n is not None),
                    )
            except llm_page_number.LLMPageNumberError as exc:
                run.errors.append(f"大模型页码识别失败：{exc}")
                add_issue(
                    book_id,
                    level="error",
                    stage="quality_check",
                    message="AI 页码识别失败",
                    detail=str(exc),
                )
                LOGGER.exception("大模型页码识别失败")
            except Exception as exc:  # noqa: BLE001
                run.errors.append(f"大模型页码识别异常：{exc}")
                add_issue(
                    book_id,
                    level="error",
                    stage="quality_check",
                    message="AI 页码识别异常",
                    detail=str(exc),
                )
                LOGGER.exception("大模型页码识别异常")

        # Step: PDF 拆分（按需）
        _set_progress(book_id, BookStatus.SPLITTING_PDF, 12, "评估是否需要拆分 PDF")
        parts_paths: List[Path] = [pdf_path]
        if cfg.pdf.auto_split and pdf_split.need_split(pdf_path, cfg.pdf.max_part_size_mb):
            split_result = pdf_split.split_pdf(pdf_path, layout["split"], cfg.pdf.max_part_size_mb)
            parts_paths = split_result.parts
            book = load_metadata(book_id)
            book.pdf_split_parts = len(parts_paths)
            save_metadata(book)
            run.pdf_split_parts = len(parts_paths)
            _set_progress(book_id, BookStatus.SPLITTING_PDF, 18, f"PDF 拆分为 {len(parts_paths)} 份")
        else:
            run.pdf_split_parts = 1

        # Step: 阿里云转换
        _set_progress(book_id, BookStatus.CONVERTING, 22, "提交 AI 转换任务")
        docx_paths: List[Path] = []
        ensure_dir(layout["aliyun_parts"])
        for index, part in enumerate(parts_paths, start=1):
            target_docx = (
                layout["aliyun"] / "raw.docx"
                if len(parts_paths) == 1
                else layout["aliyun_parts"] / f"part_{index:03d}.docx"
            )

            convert_result = _convert_with_retry(part, target_docx, cfg, layout["aliyun"], book_id)
            run.aliyun_task_ids.append(convert_result.task_id)
            docx_paths.append(convert_result.output_path)
            progress = 22 + int(28 * index / max(1, len(parts_paths)))
            _set_progress(
                book_id,
                BookStatus.CONVERTING,
                progress,
                f"AI 转换完成 {index}/{len(parts_paths)}",
            )

        book = load_metadata(book_id)
        book.aliyun_task_ids = run.aliyun_task_ids
        save_metadata(book)

        if len(docx_paths) > 1:
            merged_docx = layout["aliyun"] / "merged_raw.docx"
            docx_extract.merge_docx_files(docx_paths, merged_docx)
            raw_docx = merged_docx
        else:
            raw_docx = docx_paths[0]
        add_artifact(book_id, "raw_docx", raw_docx)

        # Step: 提取文本
        _set_progress(book_id, BookStatus.EXTRACTING, 55, "提取 Word 文本")
        paragraphs = docx_extract.extract_paragraphs(raw_docx)
        raw_text_path = layout["text"] / "raw_extracted.txt"
        raw_text_path.write_text("\n".join(paragraphs), encoding="utf-8")
        add_artifact(book_id, "raw_extracted_txt", raw_text_path)

        # Step: OCR 后页码顺序复检（针对扫描件 / 图片型 PDF，
        # 质检阶段无文本层无法判断，只能在 OCR 之后再扫一遍）
        try:
            page_check = pdf_quality.analyze_paragraph_page_numbers(
                paragraphs, total_pdf_pages=quality_report.total_pages
            )
            page_check_md = pdf_quality.render_page_number_check_markdown(page_check)
            # 追加到既有 pdf_quality_report.md，保持单一报告入口
            existing_md = report_path.read_text(encoding="utf-8") if report_path.exists() else report_md
            report_path.write_text(existing_md.rstrip() + "\n\n" + page_check_md, encoding="utf-8")
            if page_check.anomalies:
                summary = (
                    f"OCR 后页码检测发现 {len(page_check.anomalies)} 个问题"
                    f"（识别到 {len(page_check.detected)} 个页码段落 / "
                    f"PDF {quality_report.total_pages} 页）"
                )
                run.notes.append(summary + "，详见 pdf_quality_report.md。")
                add_issue(
                    book_id,
                    level="warning",
                    stage="extracting",
                    message=summary,
                    detail="\n".join(page_check.anomalies),
                )
                LOGGER.warning("书籍 %s：%s", book_id, summary)
        except Exception as exc:  # noqa: BLE001
            # 复检失败不能影响主流程，只记录到 errors 以便事后排查
            LOGGER.exception("OCR 后页码检测失败：%s", exc)
            run.errors.append(f"OCR 后页码检测失败：{exc}")
            add_issue(
                book_id,
                level="error",
                stage="extracting",
                message="OCR 后页码检测失败",
                detail=str(exc),
            )

        # Step: 文本清洗
        _set_progress(book_id, BookStatus.CLEANING, 62, "清洗文本")
        cleaned_text, stats = text_cleaning.clean_text(paragraphs, cfg.cleaning)
        cleaned_txt_path = layout["text"] / "cleaned.txt"
        cleaned_txt_path.write_text(cleaned_text, encoding="utf-8")
        add_artifact(book_id, "cleaned_txt", cleaned_txt_path)

        cleaning_report_path = layout["reports"] / "cleaning_report.md"
        cleaning_report_path.write_text(
            text_cleaning.render_cleaning_report(stats), encoding="utf-8"
        )
        add_artifact(book_id, "cleaning_report", cleaning_report_path)

        cleaned_docx_path = layout["text"] / "cleaned.docx"
        docx_extract.write_paragraphs_as_docx(
            cleaned_text.split("\n\n"), cleaned_docx_path, title=book.title
        )
        add_artifact(book_id, "cleaned_docx", cleaned_docx_path)

        # Step: 章节切分
        _set_progress(book_id, BookStatus.CHAPTERING, 70, "切分章节")
        chapters, chapter_split_method = chapter_splitter.split_by_chapter(
            cleaned_text, cfg.chapter
        )
        if chapter_split_method == "by_chars" and chapters:
            add_issue(
                book_id,
                level="info",
                stage="chaptering",
                message=f"未识别到章节标题，已按约 {cfg.chapter.fallback_max_chars_per_chapter} 字自动分节",
                detail=(
                    f"共切分为 {len(chapters)} 节（如「第01节」「第02节」），"
                    "EPUB 目录与试听音频均按这些「节」生成，而非原书章节。\n"
                    "程序识别的章节标题示例：单独一行的「第一章」「序言」「Chapter 1」等。\n"
                    "若 OCR 后正文里没有这类行，就会退回按字数分节。"
                ),
            )
        chapter_paths = chapter_splitter.write_chapters(chapters, layout["chapters"])
        chapter_infos: List[ChapterInfo] = []
        for chapter, path in zip(chapters, chapter_paths):
            rel = path.relative_to(book_dir(book_id))
            chapter_infos.append(
                ChapterInfo(
                    index=chapter.index,
                    title=chapter.title,
                    file=str(rel),
                    char_count=chapter.char_count,
                    audio_status="pending",
                )
            )
        update_chapters(book_id, chapter_infos)

        # Step: 生成 EPUB
        epub_ok = False
        if cfg.epub.enabled and chapters:
            try:
                _set_progress(book_id, BookStatus.GENERATING_EPUB, 78, "生成 EPUB")
                epub_path = layout["ebook"] / "book.epub"
                epub_generator.build_epub(
                    chapters,
                    title=book.title,
                    author=book.author,
                    language=cfg.epub.language,
                    output_path=epub_path,
                    config=cfg.epub,
                )
                add_artifact(book_id, "epub", epub_path)
                epub_ok = True
            except Exception as exc:  # noqa: BLE001
                LOGGER.exception("EPUB 生成失败")
                run.errors.append(f"EPUB 生成失败：{exc}")

        # Step: 生成音频
        audio_ok = 0
        audio_fail = 0
        if cfg.tts.enabled and chapters:
            _set_progress(book_id, BookStatus.GENERATING_AUDIO, 82, "生成章节音频")
            tts_cfg = cfg.tts
            if book.voice:
                tts_cfg = _override_voice(tts_cfg, book.voice)
            results = tts.synthesize_chapters(
                chapters,
                target_dir=layout["audio"],
                temp_dir=layout["tmp"] / "audio",
                cfg=tts_cfg,
                progress_callback=lambda done, total, msg: _set_progress(
                    book_id,
                    BookStatus.GENERATING_AUDIO,
                    82 + int(10 * done / max(1, total)),
                    msg,
                ),
            )
            for result in results:
                if result.success and result.audio_path:
                    rel = result.audio_path.relative_to(book_dir(book_id))
                    update_chapter_audio(book_id, result.chapter_index, str(rel), "done")
                    audio_ok += 1
                else:
                    update_chapter_audio(book_id, result.chapter_index, None, "failed")
                    audio_fail += 1
                    run.errors.append(
                        f"章节 {result.chapter_index} 《{result.chapter_title}》 音频失败：{result.error}"
                    )

        # Step: 打包音频
        if cfg.tts.enabled and cfg.tts.zip_audio:
            _set_progress(book_id, BookStatus.PACKAGING, 95, "打包音频")
            audio_files = sorted(layout["audio"].glob("*.mp3"))
            if audio_files:
                audio_zip = layout["audio"] / "audio_by_chapter.zip"
                packager.zip_audio_files(audio_files, audio_zip)
                add_artifact(book_id, "audio_zip", audio_zip)

        # 写报告
        run.finished_at = datetime.now()
        run.status = "done"
        run.artifacts = dict(load_metadata(book_id).artifacts)
        run_report_path = layout["reports"] / "run_report.md"
        reporter.write_report(
            reporter.render_run_report(load_metadata(book_id), run), run_report_path
        )
        add_artifact(book_id, "run_report", run_report_path)

        final_report_path = layout["reports"] / "final_report.md"
        reporter.write_report(
            reporter.render_final_report(
                load_metadata(book_id),
                load_metadata(book_id).chapters,
                epub_ok=epub_ok,
                audio_ok_count=audio_ok,
                audio_fail_count=audio_fail,
                run=run,
            ),
            final_report_path,
        )
        add_artifact(book_id, "final_report", final_report_path)

        _set_progress(book_id, BookStatus.DONE, 100, "处理完成")
        return load_metadata(book_id)

    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("书籍 %s 处理失败", book_id)
        run.errors.append(str(exc))
        run.finished_at = datetime.now()
        run.status = "failed"
        try:
            run_report_path = layout["reports"] / "run_report.md"
            reporter.write_report(
                reporter.render_run_report(load_metadata(book_id), run), run_report_path
            )
            add_artifact(book_id, "run_report", run_report_path)
        except Exception:  # noqa: BLE001
            pass
        set_status(
            book_id,
            status=BookStatus.FAILED,
            message="处理失败",
            error=str(exc),
        )
        raise


def _override_voice(cfg, voice: str):
    return replace(cfg, voice=voice)


def _convert_with_retry(
    pdf_path: Path,
    target_docx: Path,
    cfg: AppConfig,
    work_dir: Path,
    book_id: str,
):
    last_exc: Optional[Exception] = None
    for attempt in range(1, cfg.aliyun.max_retries + 1):
        try:
            return aliyun_docmind.convert_pdf_to_word(
                pdf_path,
                target_docx,
                cfg.aliyun,
                work_dir,
                progress_callback=lambda msg: set_status(
                    book_id,
                    status=BookStatus.CONVERTING,
                    message=f"[{pdf_path.name}] {msg}",
                ),
            )
        except aliyun_docmind.DocMindError as exc:
            LOGGER.warning(
                "阿里云转换失败 %s 第 %d/%d 次：%s",
                pdf_path.name,
                attempt,
                cfg.aliyun.max_retries,
                exc,
            )
            last_exc = exc
    raise PipelineError(f"AI 转换重试均失败：{last_exc}")
