"""本地配置 API：读取/保存必要环境变量到 .env。

安全边界：本项目是本地单用户工具，接口只服务于本机 Web UI。
GET 不返回密钥明文；POST 会把用户输入写入本地 .env，并热更新当前进程配置。
"""

from __future__ import annotations

import os
from pathlib import Path
from threading import Lock
from typing import Dict, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..config import PROJECT_ROOT, get_config, reload_config

router = APIRouter(prefix="/api/settings", tags=["settings"])

_ENV_PATH = PROJECT_ROOT / ".env"
_ENV_LOCK = Lock()

MANAGED_KEYS = [
    "ALIYUN_ACCESS_KEY_ID",
    "ALIYUN_ACCESS_KEY_SECRET",
    "ALIYUN_REGION",
    "DASHSCOPE_API_KEY",
    "DASH_API_BASE_URL",
    "DASH_MODEL_NAME",
    "LLM_PAGE_NUMBER_ENABLED",
    "TTS_VOICE",
    "TTS_RATE",
    "TTS_VOLUME",
]


class SettingsResponse(BaseModel):
    env_exists: bool
    env_path: str
    aliyun_access_key_id: str = ""
    aliyun_access_key_secret_configured: bool = False
    aliyun_access_key_secret_hint: str = ""
    aliyun_region: str = "cn-hangzhou"
    dashscope_api_key_configured: bool = False
    dashscope_api_key_hint: str = ""
    dash_api_base_url: str = ""
    dash_model_name: str = ""
    llm_page_number_enabled: bool = True
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    tts_rate: str = "+0%"
    tts_volume: str = "+0%"
    aliyun_configured: bool = False
    vision_configured: bool = False


class SettingsUpdate(BaseModel):
    aliyun_access_key_id: Optional[str] = Field(default=None, max_length=256)
    aliyun_access_key_secret: Optional[str] = Field(default=None, max_length=512)
    aliyun_region: Optional[str] = Field(default=None, max_length=64)
    dashscope_api_key: Optional[str] = Field(default=None, max_length=512)
    dash_api_base_url: Optional[str] = Field(default=None, max_length=512)
    dash_model_name: Optional[str] = Field(default=None, max_length=128)
    llm_page_number_enabled: Optional[bool] = None
    tts_voice: Optional[str] = Field(default=None, max_length=128)
    tts_rate: Optional[str] = Field(default=None, max_length=32)
    tts_volume: Optional[str] = Field(default=None, max_length=32)


def _mask(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "已配置"
    return f"{value[:4]}…{value[-4:]}"


def _read_env_file(path: Path = _ENV_PATH) -> Dict[str, str]:
    data: Dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data


def _quote_env(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if any(ch in value for ch in [" ", "#", "\n", "\r", "\t", '"', "'"]):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _write_env(updates: Dict[str, str], path: Path = _ENV_PATH) -> None:
    existing_lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen = set()
    lines = []

    for line in existing_lines:
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            lines.append(f"{key}={_quote_env(updates[key])}")
            seen.add(key)
        else:
            lines.append(line)

    if not existing_lines:
        lines.extend([
            "# book2audio local secrets. Do not commit this file.",
            "OCR_ENGINE=aliyun_docmind",
            "",
        ])

    missing = [key for key in MANAGED_KEYS if key in updates and key not in seen]
    if missing and lines and lines[-1].strip():
        lines.append("")
    for key in missing:
        lines.append(f"{key}={_quote_env(updates[key])}")

    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _current_response() -> SettingsResponse:
    cfg = get_config()
    env_data = _read_env_file()
    secret = cfg.aliyun.access_key_secret
    dash_key = cfg.llm.api_key
    return SettingsResponse(
        env_exists=_ENV_PATH.exists(),
        env_path=str(_ENV_PATH),
        aliyun_access_key_id="",
        aliyun_access_key_secret_configured=bool(secret),
        aliyun_access_key_secret_hint=_mask(secret),
        aliyun_region=cfg.aliyun.region,
        dashscope_api_key_configured=bool(dash_key),
        dashscope_api_key_hint=_mask(dash_key),
        dash_api_base_url=cfg.llm.api_base_url,
        dash_model_name=cfg.llm.vision_model,
        llm_page_number_enabled=cfg.llm.page_number_enabled,
        tts_voice=cfg.tts.voice,
        tts_rate=cfg.tts.rate,
        tts_volume=cfg.tts.volume,
        aliyun_configured=bool(cfg.aliyun.access_key_id and cfg.aliyun.access_key_secret),
        vision_configured=bool(cfg.llm.api_key and cfg.llm.api_base_url and cfg.llm.vision_model),
    )


@router.get("", response_model=SettingsResponse)
def get_settings() -> SettingsResponse:
    return _current_response()


@router.post("", response_model=SettingsResponse)
def save_settings(payload: SettingsUpdate) -> SettingsResponse:
    updates: Dict[str, str] = {}

    def put(key: str, value: Optional[str]) -> None:
        if value is None:
            return
        updates[key] = value.strip()

    put("ALIYUN_ACCESS_KEY_ID", payload.aliyun_access_key_id)
    # 密钥输入框留空表示保留原值；输入新值才覆盖。
    if payload.aliyun_access_key_secret is not None and payload.aliyun_access_key_secret.strip():
        put("ALIYUN_ACCESS_KEY_SECRET", payload.aliyun_access_key_secret)
    put("ALIYUN_REGION", payload.aliyun_region)
    if payload.dashscope_api_key is not None and payload.dashscope_api_key.strip():
        put("DASHSCOPE_API_KEY", payload.dashscope_api_key)
    put("DASH_API_BASE_URL", payload.dash_api_base_url)
    put("DASH_MODEL_NAME", payload.dash_model_name)
    if payload.llm_page_number_enabled is not None:
        put("LLM_PAGE_NUMBER_ENABLED", "true" if payload.llm_page_number_enabled else "false")
    put("TTS_VOICE", payload.tts_voice)
    put("TTS_RATE", payload.tts_rate)
    put("TTS_VOLUME", payload.tts_volume)

    with _ENV_LOCK:
        _write_env(updates)
        for key, value in updates.items():
            os.environ[key] = value
        reload_config()

    return _current_response()
