"""book2audio 命令行入口。

支持的子命令：

    python book2audio.py run --input ./input --output ./output
    python book2audio.py run --file ./input/书名.pdf
    python book2audio.py convert --file ./input/书名.pdf
    python book2audio.py clean --docx ./output/书名/aliyun/raw.docx
    python book2audio.py epub --text ./output/书名/text/cleaned.txt
    python book2audio.py tts --text ./output/书名/text/cleaned.txt
    python book2audio.py resume --book 书名_id
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Iterable, List

from backend.config import get_config
from backend.models import BookMetadata, BookStatus
from backend.pipeline import run_pipeline
from backend.services import (
    aliyun_docmind,
    chapter_splitter,
    docx_extract,
    epub_generator,
    text_cleaning,
    tts,
)
from backend.services.aliyun_docmind import disable_proxy_for_process
from backend.state import (
    book_dir,
    book_exists,
    load_metadata,
    save_metadata,
)
from backend.utils import (
    ensure_dir,
    generate_book_id,
    get_logger,
    init_logging,
    md5_file,
)

LOGGER = get_logger("cli")


def _create_book_for_pdf(pdf_path: Path) -> BookMetadata:
    cfg = get_config()
    title = pdf_path.stem
    book_id = generate_book_id(title)
    target_dir = book_dir(book_id)
    ensure_dir(target_dir)
    meta = BookMetadata(
        book_id=book_id,
        title=title,
        author="",
        voice=cfg.tts.voice,
        status=BookStatus.CREATED,
    )
    save_metadata(meta)
    source_dir = ensure_dir(target_dir / "source")
    dest = source_dir / "original.pdf"
    shutil.copyfile(pdf_path, dest)
    meta.source_pdf = str(dest.relative_to(target_dir))
    meta.source_size_bytes = dest.stat().st_size
    meta.source_md5 = md5_file(dest)
    meta.status = BookStatus.UPLOADED
    save_metadata(meta)
    LOGGER.info("已创建书籍 %s (%s)", title, book_id)
    return meta


def _iter_pdfs(paths: Iterable[Path]) -> List[Path]:
    files: List[Path] = []
    for p in paths:
        if p.is_dir():
            files.extend(sorted(p.glob("*.pdf")))
        elif p.suffix.lower() == ".pdf":
            files.append(p)
    return files


def cmd_run(args: argparse.Namespace) -> int:
    pdfs: List[Path] = []
    if args.file:
        pdfs.append(Path(args.file))
    elif args.input:
        pdfs.extend(_iter_pdfs([Path(args.input)]))
    else:
        cfg = get_config()
        pdfs.extend(_iter_pdfs([cfg.input_dir]))
    if not pdfs:
        print("没有找到 PDF 文件。", file=sys.stderr)
        return 1
    exit_code = 0
    for pdf in pdfs:
        LOGGER.info("开始处理 %s", pdf)
        meta = _create_book_for_pdf(pdf)
        try:
            run_pipeline(meta.book_id)
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("处理 %s 失败：%s", pdf, exc)
            exit_code = 2
    return exit_code


def cmd_convert(args: argparse.Namespace) -> int:
    pdf_path = Path(args.file)
    if not pdf_path.exists():
        print(f"PDF 不存在：{pdf_path}", file=sys.stderr)
        return 1
    cfg = get_config()
    meta = _create_book_for_pdf(pdf_path)
    work = book_dir(meta.book_id) / "aliyun"
    ensure_dir(work)
    result = aliyun_docmind.convert_pdf_to_word(
        pdf_path,
        work / "raw.docx",
        cfg.aliyun,
        work,
    )
    print(f"已转换：{result.output_path}")
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    cfg = get_config()
    docx_path = Path(args.docx)
    if not docx_path.exists():
        print(f"DOCX 不存在：{docx_path}", file=sys.stderr)
        return 1
    paragraphs = docx_extract.extract_paragraphs(docx_path)
    cleaned, stats = text_cleaning.clean_text(paragraphs, cfg.cleaning)
    out_dir = docx_path.parent.parent / "text"
    ensure_dir(out_dir)
    (out_dir / "cleaned.txt").write_text(cleaned, encoding="utf-8")
    (out_dir.parent / "reports").mkdir(parents=True, exist_ok=True)
    (out_dir.parent / "reports" / "cleaning_report.md").write_text(
        text_cleaning.render_cleaning_report(stats), encoding="utf-8"
    )
    docx_extract.write_paragraphs_as_docx(
        cleaned.split("\n\n"), out_dir / "cleaned.docx", title=docx_path.stem
    )
    print(f"清洗完成：{out_dir / 'cleaned.txt'}")
    return 0


def cmd_epub(args: argparse.Namespace) -> int:
    cfg = get_config()
    text_path = Path(args.text)
    if not text_path.exists():
        print(f"文本不存在：{text_path}", file=sys.stderr)
        return 1
    text = text_path.read_text(encoding="utf-8")
    chapters, _method = chapter_splitter.split_by_chapter(text, cfg.chapter)
    out_path = text_path.parent.parent / "ebook" / "book.epub"
    epub_generator.build_epub(
        chapters,
        title=args.title or text_path.stem,
        author=args.author or "",
        language=cfg.epub.language,
        output_path=out_path,
        config=cfg.epub,
    )
    print(f"已生成 EPUB：{out_path}")
    return 0


def cmd_tts(args: argparse.Namespace) -> int:
    cfg = get_config()
    text_path = Path(args.text)
    if not text_path.exists():
        print(f"文本不存在：{text_path}", file=sys.stderr)
        return 1
    text = text_path.read_text(encoding="utf-8")
    chapters, _method = chapter_splitter.split_by_chapter(text, cfg.chapter)
    target_dir = text_path.parent.parent / "audio"
    temp_dir = text_path.parent.parent / "tmp" / "audio"
    results = tts.synthesize_chapters(chapters, target_dir, temp_dir, cfg.tts)
    for r in results:
        status = "✅" if r.success else f"❌ {r.error}"
        print(f"{r.chapter_index:03d} {r.chapter_title} -> {status}")
    return 0 if all(r.success for r in results) else 2


def cmd_resume(args: argparse.Namespace) -> int:
    book_id = args.book
    if not book_exists(book_id):
        print(f"书籍不存在：{book_id}", file=sys.stderr)
        return 1
    meta = load_metadata(book_id)
    LOGGER.info("续跑书籍 %s (当前状态 %s)", meta.title, meta.status)
    run_pipeline(book_id)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="book2audio CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="处理单本书或整目录")
    run.add_argument("--file", help="单本书 PDF 路径")
    run.add_argument("--input", help="包含多本 PDF 的目录")
    run.add_argument("--output", help="输出目录（暂未使用，按 config.yaml 配置）")
    run.set_defaults(func=cmd_run)

    convert = sub.add_parser("convert", help="只执行阿里云 PDF 转 Word")
    convert.add_argument("--file", required=True, help="PDF 路径")
    convert.set_defaults(func=cmd_convert)

    clean = sub.add_parser("clean", help="只执行文本清洗")
    clean.add_argument("--docx", required=True, help="原始 DOCX 路径")
    clean.set_defaults(func=cmd_clean)

    epub = sub.add_parser("epub", help="只生成 EPUB")
    epub.add_argument("--text", required=True, help="清洗后的纯文本路径")
    epub.add_argument("--title", help="书名（默认取文件名）")
    epub.add_argument("--author", help="作者")
    epub.set_defaults(func=cmd_epub)

    tts_p = sub.add_parser("tts", help="只生成 MP3 音频")
    tts_p.add_argument("--text", required=True, help="清洗后的纯文本路径")
    tts_p.set_defaults(func=cmd_tts)

    resume = sub.add_parser("resume", help="基于 book_id 续跑")
    resume.add_argument("--book", required=True, help="书籍 ID（output 目录下的子目录名）")
    resume.set_defaults(func=cmd_resume)

    return parser


def main() -> int:
    cfg = get_config()
    init_logging(cfg.logs_dir)
    if not cfg.aliyun.use_system_proxy:
        disable_proxy_for_process()
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
