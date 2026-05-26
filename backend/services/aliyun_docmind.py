"""阿里云文档智能：提交 PDF 转 Word 任务并轮询下载结果。

依赖：
    alibabacloud_docmind_api20220711
    alibabacloud_tea_openapi
    alibabacloud_tea_util
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional

import httpx

from alibabacloud_docmind_api20220711 import models as docmind_models
from alibabacloud_docmind_api20220711.client import Client as DocMindClient
from alibabacloud_tea_openapi import models as open_api_models
from alibabacloud_tea_util import models as util_models

from ..config import AliyunConfig
from ..utils import ensure_dir, get_logger

LOGGER = get_logger(__name__)


# 阿里云 SDK / OSS 上传走 requests，底层会读这些代理环境变量。
# 当系统里挂着不可用的本地代理（Clash/Surge 等）时会卡死，
# 默认在调用阿里云 API 时全部跳过。
_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "SOCKS_PROXY",
    "SOCKS5_PROXY",
    "socks_proxy",
    "socks5_proxy",
)

_PROXY_DISABLED_FOR_PROCESS = False


def disable_proxy_for_process() -> None:
    """在进程级别永久清除代理环境变量。

    阿里云本地服务通常不需要代理，且 SDK 内部还会用 requests 库主动读取
    HTTP_PROXY / HTTPS_PROXY。若用户挂着死代理，会直接连接失败。
    在 server 启动时调用此函数可彻底规避问题。
    """

    global _PROXY_DISABLED_FOR_PROCESS
    if _PROXY_DISABLED_FOR_PROCESS:
        return
    _PROXY_DISABLED_FOR_PROCESS = True
    cleared: Dict[str, str] = {}
    for key in _PROXY_ENV_KEYS:
        if key in os.environ:
            cleared[key] = os.environ.pop(key)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    if cleared:
        LOGGER.info(
            "已为本进程清除代理环境变量：%s",
            ", ".join(f"{k}={v}" for k, v in cleared.items()),
        )


@contextlib.contextmanager
def _without_proxy_env(enabled: bool) -> Iterator[None]:
    """临时清除代理环境变量，避免阿里云调用走死代理。"""

    if not enabled:
        yield
        return
    saved: Dict[str, str] = {}
    for key in _PROXY_ENV_KEYS:
        if key in os.environ:
            saved[key] = os.environ.pop(key)
    # NO_PROXY 设为通配，告诉 requests / urllib3 即使后续被读到代理也别走
    saved_no_proxy = os.environ.get("NO_PROXY"), os.environ.get("no_proxy")
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    try:
        yield
    finally:
        for key, val in saved.items():
            os.environ[key] = val
        if saved_no_proxy[0] is None:
            os.environ.pop("NO_PROXY", None)
        else:
            os.environ["NO_PROXY"] = saved_no_proxy[0]
        if saved_no_proxy[1] is None:
            os.environ.pop("no_proxy", None)
        else:
            os.environ["no_proxy"] = saved_no_proxy[1]


def _runtime_options(cfg: AliyunConfig) -> util_models.RuntimeOptions:
    runtime = util_models.RuntimeOptions()
    runtime.connect_timeout = 30_000
    runtime.read_timeout = 120_000
    if not cfg.use_system_proxy:
        runtime.no_proxy = "*"
        runtime.http_proxy = ""
        runtime.https_proxy = ""
    return runtime


class DocMindError(RuntimeError):
    pass


@dataclass
class ConvertResult:
    task_id: str
    download_url: str
    size: int
    md5: Optional[str]
    output_path: Path


def _build_client(cfg: AliyunConfig) -> DocMindClient:
    if not cfg.access_key_id or not cfg.access_key_secret:
        raise DocMindError(
            "阿里云 AccessKey 未配置，请检查 .env 中的 ALIYUN_ACCESS_KEY_ID 与 ALIYUN_ACCESS_KEY_SECRET。"
        )
    config = open_api_models.Config(
        access_key_id=cfg.access_key_id,
        access_key_secret=cfg.access_key_secret,
    )
    config.endpoint = cfg.endpoint
    return DocMindClient(config)


def _safe_to_map(obj: Any) -> Any:
    """将阿里云 SDK 返回的对象尽量转成 dict / 原生 Python。"""

    if obj is None:
        return None
    if hasattr(obj, "to_map") and callable(obj.to_map):
        try:
            return obj.to_map()
        except Exception:  # noqa: BLE001
            pass
    if isinstance(obj, (list, tuple)):
        return [_safe_to_map(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _safe_to_map(v) for k, v in obj.items()}
    return obj


def submit_pdf_to_word(
    pdf_path: Path,
    cfg: AliyunConfig,
    work_dir: Path,
) -> str:
    """提交 PDF 转 Word 任务，返回 task_id。"""

    client = _build_client(cfg)
    ensure_dir(work_dir)

    LOGGER.info("提交阿里云转换任务：%s", pdf_path.name)
    with pdf_path.open("rb") as fh:
        request = docmind_models.SubmitConvertPdfToWordJobAdvanceRequest(
            file_url_object=fh,
            file_name=pdf_path.name,
        )
        runtime = _runtime_options(cfg)
        try:
            with _without_proxy_env(not cfg.use_system_proxy):
                response = client.submit_convert_pdf_to_word_job_advance(request, runtime)
        except Exception as exc:  # noqa: BLE001
            raise DocMindError(f"阿里云提交任务失败：{exc}") from exc

    body_map = _safe_to_map(response.body) or {}
    task_id = (
        body_map.get("Data", {}).get("Id")
        if isinstance(body_map.get("Data"), dict)
        else None
    )
    if not task_id and hasattr(response.body, "data") and response.body.data is not None:
        task_id = getattr(response.body.data, "id", None)
    if not task_id:
        raise DocMindError(f"未能获取阿里云任务 ID，返回：{body_map}")

    task_log = work_dir / "aliyun_task.json"
    history: list = []
    if task_log.exists():
        try:
            history = json.loads(task_log.read_text(encoding="utf-8"))
            if not isinstance(history, list):
                history = []
        except json.JSONDecodeError:
            history = []
    history.append(
        {
            "task_id": task_id,
            "file": str(pdf_path),
            "submitted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "submit_response": body_map,
        }
    )
    task_log.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    LOGGER.info("阿里云任务已提交：task_id=%s", task_id)
    return task_id


def poll_result(
    task_id: str,
    cfg: AliyunConfig,
    work_dir: Path,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Any:
    """轮询任务直到完成，返回 data 字段（dict 或 list，由阿里云决定）。"""

    client = _build_client(cfg)
    ensure_dir(work_dir)
    poll_log = work_dir / "aliyun_polling.log"

    deadline = time.time() + cfg.timeout_minutes * 60
    interval = max(2, cfg.poll_interval_seconds)
    attempt = 0

    while time.time() < deadline:
        attempt += 1
        try:
            request = docmind_models.GetDocumentConvertResultRequest(id=task_id)
            with _without_proxy_env(not cfg.use_system_proxy):
                response = client.get_document_convert_result(request)
        except Exception as exc:  # noqa: BLE001
            with poll_log.open("a", encoding="utf-8") as log:
                log.write(
                    f"[{time.strftime('%H:%M:%S')}] 轮询失败 #{attempt} task={task_id} err={exc}\n"
                )
            if attempt >= cfg.max_retries:
                raise DocMindError(f"轮询阿里云结果失败：{exc}") from exc
            time.sleep(interval)
            continue

        body_map = _safe_to_map(response.body) or {}
        completed = bool(body_map.get("Completed"))
        status = body_map.get("Status")
        with poll_log.open("a", encoding="utf-8") as log:
            log.write(
                f"[{time.strftime('%H:%M:%S')}] task={task_id} attempt={attempt} "
                f"completed={completed} status={status}\n"
            )

        # 关键修正：阿里云 DocMind 在 Completed=False 时，Status 字段会带着
        # "Fail" / "Running" 这种中间值（不代表真正失败）。只有 Completed=True
        # 之后的 Status 才有"成 / 败"语义。这里对外只展示已落定的状态，避免
        # 前端看到"第 1 次轮询，状态 Fail"误以为已经失败。
        if progress_callback is not None:
            if completed:
                if status == "Success":
                    display = "已完成"
                else:
                    display = f"失败（{status}）"
            else:
                display = "处理中"
            progress_callback(f"AI 转换：第 {attempt} 次轮询，{display}")

        if completed:
            if status == "Success":
                data = body_map.get("Data")
                if data is None:
                    data = {}
                LOGGER.info("阿里云任务完成：%s", task_id)
                with poll_log.open("a", encoding="utf-8") as log:
                    log.write(
                        f"[{time.strftime('%H:%M:%S')}] task={task_id} data="
                        f"{json.dumps(data, ensure_ascii=False)}\n"
                    )
                return data
            raise DocMindError(f"阿里云任务失败：{body_map}")

        time.sleep(interval)

    raise DocMindError(f"阿里云任务 {task_id} 超时（{cfg.timeout_minutes} 分钟）")


def download_docx(url: str, target_path: Path, use_system_proxy: bool = False) -> Path:
    ensure_dir(target_path.parent)
    LOGGER.info("下载转换结果：%s -> %s", url, target_path)
    client_kwargs = {"timeout": 180.0, "follow_redirects": True}
    if not use_system_proxy:
        client_kwargs["trust_env"] = False
    with httpx.Client(**client_kwargs) as client:
        with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                raise DocMindError(f"下载结果失败：HTTP {resp.status_code}")
            with target_path.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1024 * 64):
                    if chunk:
                        fh.write(chunk)
    return target_path


def _normalize_result_items(data: Any) -> list[Dict[str, Any]]:
    """阿里云返回的 Data 可能是 dict（单文件）或 list（多文件/分段），统一成 list[dict]。"""

    if data is None:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        items: list[Dict[str, Any]] = []
        for idx, item in enumerate(data):
            if not isinstance(item, dict):
                raise DocMindError(
                    f"阿里云返回 Data 第 {idx} 项不是 dict：{item!r}"
                )
            items.append(item)
        return items
    raise DocMindError(f"阿里云返回 Data 类型异常：{type(data).__name__} -> {data!r}")


def _pick_url(item: Dict[str, Any]) -> Optional[str]:
    return item.get("Url") or item.get("url") or item.get("DownloadUrl") or item.get("downloadUrl")


def convert_pdf_to_word(
    pdf_path: Path,
    output_docx: Path,
    cfg: AliyunConfig,
    work_dir: Path,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> ConvertResult:
    """整流程：提交 + 轮询 + 下载，输出 docx 路径。"""

    task_id = submit_pdf_to_word(pdf_path, cfg, work_dir)
    data = poll_result(task_id, cfg, work_dir, progress_callback=progress_callback)
    items = _normalize_result_items(data)
    if not items:
        raise DocMindError(f"阿里云任务返回 Data 为空：{data!r}")

    first_url = _pick_url(items[0])
    if not first_url:
        raise DocMindError(f"阿里云任务返回缺少 URL：{data!r}")

    if len(items) == 1:
        download_docx(first_url, output_docx, use_system_proxy=cfg.use_system_proxy)
        primary = items[0]
    else:
        # 多文件返回（极少见，一般出现在阿里云内部对长文档再次分段），
        # 全部下载后合并为单个 docx，保持与上层 pipeline 的「单文件输出」约定一致。
        LOGGER.warning(
            "阿里云任务 %s 返回 %d 个结果文件，将下载后合并", task_id, len(items)
        )
        parts_dir = work_dir / f"{output_docx.stem}_parts"
        ensure_dir(parts_dir)
        part_paths: list[Path] = []
        for idx, item in enumerate(items, start=1):
            url = _pick_url(item)
            if not url:
                raise DocMindError(
                    f"阿里云任务返回第 {idx} 项缺少 URL：{item!r}"
                )
            part_path = parts_dir / f"part_{idx:03d}.docx"
            download_docx(url, part_path, use_system_proxy=cfg.use_system_proxy)
            part_paths.append(part_path)
        # 延迟导入，避免与 docx_extract 之间的循环依赖。
        from . import docx_extract  # noqa: WPS433
        docx_extract.merge_docx_files(part_paths, output_docx)
        primary = items[0]

    size_val = primary.get("Size") or primary.get("size")
    return ConvertResult(
        task_id=task_id,
        download_url=first_url,
        size=int(size_val) if size_val is not None else output_docx.stat().st_size,
        md5=primary.get("Md5") or primary.get("md5"),
        output_path=output_docx,
    )
