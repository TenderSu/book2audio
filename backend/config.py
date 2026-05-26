"""配置加载：从 .env 与 config.yaml 读取。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class AliyunConfig:
    access_key_id: str = ""
    access_key_secret: str = ""
    region: str = "cn-hangzhou"
    endpoint: str = "docmind-api.cn-hangzhou.aliyuncs.com"
    timeout_minutes: int = 60
    poll_interval_seconds: int = 5
    max_retries: int = 3
    # 阿里云国内服务通常不需要走系统代理；若必须走代理，把此项改为 true
    use_system_proxy: bool = False


@dataclass
class TTSConfig:
    provider: str = "edge"
    voice: str = "zh-CN-XiaoxiaoNeural"
    rate: str = "+0%"
    volume: str = "+0%"
    max_chars_per_segment: int = 4000
    output_format: str = "mp3"
    enabled: bool = True
    zip_audio: bool = True
    concurrency: int = 2


@dataclass
class PDFConfig:
    max_part_size_mb: int = 80
    auto_split: bool = True
    quality_check: bool = True
    detect_duplicate_pages: bool = True
    detect_rotation: bool = True
    detect_blur: bool = True
    detect_page_number_order: bool = True
    blur_threshold: float = 100.0
    blank_pixel_ratio: float = 0.995
    thumbnail_dpi: int = 72


@dataclass
class CleaningConfig:
    mode: str = "full_text"
    remove_headers_footers: bool = True
    remove_page_numbers: bool = True
    remove_extra_spaces: bool = True
    merge_broken_paragraphs: bool = True
    remove_images: bool = True
    normalize_punctuation: bool = True
    min_repeat_header_count: int = 3
    header_footer_max_length: int = 30


@dataclass
class ChapterConfig:
    detect_chapters: bool = True
    fallback_max_chars_per_chapter: int = 8000
    min_chapter_chars: int = 200


@dataclass
class EpubConfig:
    enabled: bool = True
    title_from_book_name: bool = True
    language: str = "zh-CN"
    include_toc: bool = True


@dataclass
class LLMConfig:
    """大模型相关配置：当前仅用于扫描件 PDF 的页码识别。

    通过 OpenAI 兼容接口调用，支持阿里云 DashScope、OneAPI、自建网关等。
    """

    page_number_enabled: bool = True
    api_key: str = ""
    # 阿里云 DashScope 北京区默认端点。可在 .env 用 DASH_API_BASE_URL 覆盖。
    api_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    vision_model: str = "qwen3.6-plus"
    # 仅对扫描件（无文本层）启用大模型识别；普通可读 PDF 不调用，省钱
    only_for_scanned: bool = True
    # 送给模型的区域：full / header / footer / header_and_footer。
    # 默认 full（整页）因为页码在不同书的位置差异极大（顶/底/角落都可能）。
    image_region: str = "full"
    # 当 region 是 header / footer / header_and_footer 时各占的高度比例
    header_ratio: float = 0.18
    footer_ratio: float = 0.18
    # 渲染 DPI（整页时降低以省 token / 加速）
    render_dpi: int = 120
    # 并发调用数（整页推理较慢，2 路并发对 sk-sp 子项目 key 稳定性更好）
    concurrency: int = 2
    # 单页超时（秒）。整页 + qwen3.6-plus 偶尔会到 60+ 秒，留足余量
    request_timeout: int = 120
    # 单页失败重试次数（不算首次）
    retries_per_page: int = 1


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    reload: bool = False


@dataclass
class AppConfig:
    project_root: Path = PROJECT_ROOT
    input_dir: Path = PROJECT_ROOT / "input"
    output_dir: Path = PROJECT_ROOT / "output"
    workdir: Path = PROJECT_ROOT / "workdir"
    logs_dir: Path = PROJECT_ROOT / "logs"
    server: ServerConfig = field(default_factory=ServerConfig)
    pdf: PDFConfig = field(default_factory=PDFConfig)
    aliyun: AliyunConfig = field(default_factory=AliyunConfig)
    cleaning: CleaningConfig = field(default_factory=CleaningConfig)
    chapter: ChapterConfig = field(default_factory=ChapterConfig)
    epub: EpubConfig = field(default_factory=EpubConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)

    def ensure_dirs(self) -> None:
        for d in (self.input_dir, self.output_dir, self.workdir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)


_config: Optional[AppConfig] = None


def _resolve_path(p: str | os.PathLike[str]) -> Path:
    path = Path(p)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _load_yaml(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"config.yaml 根节点必须是 mapping，但得到 {type(data).__name__}")
    return data


def load_config(config_path: Optional[Path] = None) -> AppConfig:
    """加载配置，先读 config.yaml，再用 .env 中相关变量覆盖。"""

    global _config
    load_dotenv(PROJECT_ROOT / ".env", override=True)

    cfg_path = config_path or (PROJECT_ROOT / "config.yaml")
    raw = _load_yaml(cfg_path)

    config = AppConfig()
    config.input_dir = _resolve_path(raw.get("input_dir", config.input_dir))
    config.output_dir = _resolve_path(raw.get("output_dir", config.output_dir))
    config.workdir = _resolve_path(raw.get("workdir", config.workdir))
    config.logs_dir = _resolve_path(raw.get("logs_dir", config.logs_dir))

    if "server" in raw:
        s = raw["server"] or {}
        config.server = ServerConfig(
            host=s.get("host", config.server.host),
            port=int(s.get("port", config.server.port)),
            reload=bool(s.get("reload", config.server.reload)),
        )

    if "pdf" in raw:
        p = raw["pdf"] or {}
        config.pdf = PDFConfig(
            max_part_size_mb=int(p.get("max_part_size_mb", config.pdf.max_part_size_mb)),
            auto_split=bool(p.get("auto_split", config.pdf.auto_split)),
            quality_check=bool(p.get("quality_check", config.pdf.quality_check)),
            detect_duplicate_pages=bool(
                p.get("detect_duplicate_pages", config.pdf.detect_duplicate_pages)
            ),
            detect_rotation=bool(p.get("detect_rotation", config.pdf.detect_rotation)),
            detect_blur=bool(p.get("detect_blur", config.pdf.detect_blur)),
            detect_page_number_order=bool(
                p.get("detect_page_number_order", config.pdf.detect_page_number_order)
            ),
            blur_threshold=float(p.get("blur_threshold", config.pdf.blur_threshold)),
            blank_pixel_ratio=float(p.get("blank_pixel_ratio", config.pdf.blank_pixel_ratio)),
            thumbnail_dpi=int(p.get("thumbnail_dpi", config.pdf.thumbnail_dpi)),
        )

    if "aliyun_docmind" in raw:
        a = raw["aliyun_docmind"] or {}
        config.aliyun = AliyunConfig(
            endpoint=a.get("endpoint", config.aliyun.endpoint),
            region=a.get("region", config.aliyun.region),
            timeout_minutes=int(a.get("timeout_minutes", config.aliyun.timeout_minutes)),
            poll_interval_seconds=int(
                a.get("poll_interval_seconds", config.aliyun.poll_interval_seconds)
            ),
            max_retries=int(a.get("max_retries", config.aliyun.max_retries)),
            use_system_proxy=bool(
                a.get("use_system_proxy", config.aliyun.use_system_proxy)
            ),
        )

    if "cleaning" in raw:
        c = raw["cleaning"] or {}
        config.cleaning = CleaningConfig(
            mode=c.get("mode", config.cleaning.mode),
            remove_headers_footers=bool(
                c.get("remove_headers_footers", config.cleaning.remove_headers_footers)
            ),
            remove_page_numbers=bool(
                c.get("remove_page_numbers", config.cleaning.remove_page_numbers)
            ),
            remove_extra_spaces=bool(
                c.get("remove_extra_spaces", config.cleaning.remove_extra_spaces)
            ),
            merge_broken_paragraphs=bool(
                c.get("merge_broken_paragraphs", config.cleaning.merge_broken_paragraphs)
            ),
            remove_images=bool(c.get("remove_images", config.cleaning.remove_images)),
            normalize_punctuation=bool(
                c.get("normalize_punctuation", config.cleaning.normalize_punctuation)
            ),
            min_repeat_header_count=int(
                c.get("min_repeat_header_count", config.cleaning.min_repeat_header_count)
            ),
            header_footer_max_length=int(
                c.get("header_footer_max_length", config.cleaning.header_footer_max_length)
            ),
        )

    if "chapter" in raw:
        ch = raw["chapter"] or {}
        config.chapter = ChapterConfig(
            detect_chapters=bool(ch.get("detect_chapters", config.chapter.detect_chapters)),
            fallback_max_chars_per_chapter=int(
                ch.get(
                    "fallback_max_chars_per_chapter",
                    config.chapter.fallback_max_chars_per_chapter,
                )
            ),
            min_chapter_chars=int(ch.get("min_chapter_chars", config.chapter.min_chapter_chars)),
        )

    if "epub" in raw:
        e = raw["epub"] or {}
        config.epub = EpubConfig(
            enabled=bool(e.get("enabled", config.epub.enabled)),
            title_from_book_name=bool(
                e.get("title_from_book_name", config.epub.title_from_book_name)
            ),
            language=e.get("language", config.epub.language),
            include_toc=bool(e.get("include_toc", config.epub.include_toc)),
        )

    if "llm" in raw:
        l = raw["llm"] or {}
        config.llm = LLMConfig(
            page_number_enabled=bool(
                l.get("page_number_enabled", config.llm.page_number_enabled)
            ),
            api_base_url=l.get("api_base_url", config.llm.api_base_url),
            vision_model=l.get("vision_model", config.llm.vision_model),
            only_for_scanned=bool(l.get("only_for_scanned", config.llm.only_for_scanned)),
            image_region=l.get("image_region", config.llm.image_region),
            header_ratio=float(l.get("header_ratio", config.llm.header_ratio)),
            footer_ratio=float(l.get("footer_ratio", config.llm.footer_ratio)),
            render_dpi=int(l.get("render_dpi", config.llm.render_dpi)),
            concurrency=int(l.get("concurrency", config.llm.concurrency)),
            request_timeout=int(l.get("request_timeout", config.llm.request_timeout)),
            retries_per_page=int(l.get("retries_per_page", config.llm.retries_per_page)),
        )

    if "text_to_speech" in raw:
        t = raw["text_to_speech"] or {}
        config.tts = TTSConfig(
            enabled=bool(t.get("enabled", config.tts.enabled)),
            provider=t.get("provider", config.tts.provider),
            voice=t.get("voice", config.tts.voice),
            rate=t.get("rate", config.tts.rate),
            volume=t.get("volume", config.tts.volume),
            max_chars_per_segment=int(
                t.get("max_chars_per_segment", config.tts.max_chars_per_segment)
            ),
            output_format=t.get("output_format", config.tts.output_format),
            zip_audio=bool(t.get("zip_audio", config.tts.zip_audio)),
            concurrency=int(t.get("concurrency", config.tts.concurrency)),
        )

    # 用 .env 覆盖关键字段
    config.aliyun.access_key_id = os.getenv("ALIYUN_ACCESS_KEY_ID", "").strip()
    # 兼容方案文档与用户的 .env：两种命名都接受
    config.aliyun.access_key_secret = (
        os.getenv("ALIYUN_ACCESS_KEY_SECRET", "").strip()
        or os.getenv("ALIYUN_KEY_SECRET", "").strip()
    )
    env_region = os.getenv("ALIYUN_REGION", "").strip()
    if env_region:
        config.aliyun.region = env_region
        if "docmind-api" in config.aliyun.endpoint:
            config.aliyun.endpoint = f"docmind-api.{env_region}.aliyuncs.com"

    # 大模型相关：.env 覆盖 config.yaml
    # API key 同时接受多种命名（兼容用户已有的不同写法）
    config.llm.api_key = (
        os.getenv("DASHSCOPE_API_KEY", "").strip()
        or os.getenv("DASH_API_KEY", "").strip()
        or os.getenv("LLM_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
    )
    env_base_url = (
        os.getenv("DASH_API_BASE_URL", "").strip()
        or os.getenv("LLM_API_BASE_URL", "").strip()
        or os.getenv("OPENAI_BASE_URL", "").strip()
    )
    if env_base_url:
        config.llm.api_base_url = env_base_url
    env_llm_model = (
        os.getenv("DASH_MODEL_NAME", "").strip()
        or os.getenv("LLM_VISION_MODEL", "").strip()
    )
    if env_llm_model:
        config.llm.vision_model = env_llm_model
    env_llm_enabled = os.getenv("LLM_PAGE_NUMBER_ENABLED", "").strip().lower()
    if env_llm_enabled in {"true", "1", "yes", "on"}:
        config.llm.page_number_enabled = True
    elif env_llm_enabled in {"false", "0", "no", "off"}:
        config.llm.page_number_enabled = False

    env_voice = os.getenv("TTS_VOICE", "").strip()
    if env_voice:
        config.tts.voice = env_voice
    env_rate = os.getenv("TTS_RATE", "").strip()
    if env_rate:
        config.tts.rate = env_rate
    env_volume = os.getenv("TTS_VOLUME", "").strip()
    if env_volume:
        config.tts.volume = env_volume

    config.ensure_dirs()
    _config = config
    return config


def reload_config() -> AppConfig:
    """重新读取 config.yaml 与 .env，用于前端保存配置后热生效。"""

    global _config
    _config = None
    return load_config()


def get_config() -> AppConfig:
    if _config is None:
        return load_config()
    return _config
