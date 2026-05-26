"""FastAPI 应用工厂。"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import build_router
from .config import PROJECT_ROOT, get_config
from .services.aliyun_docmind import disable_proxy_for_process
from .utils import init_logging


def create_app() -> FastAPI:
    cfg = get_config()
    init_logging(cfg.logs_dir)
    if not cfg.aliyun.use_system_proxy:
        disable_proxy_for_process()

    app = FastAPI(title="book2audio", description="纸质书转可听电子书工具", version="0.1.0")
    app.include_router(build_router())

    frontend_dir: Path = PROJECT_ROOT / "frontend"
    if frontend_dir.exists():
        app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(str(frontend_dir / "index.html"))

    @app.get("/api/health")
    def health() -> dict:
        current_cfg = get_config()
        return {
            "ok": True,
            "input_dir": str(current_cfg.input_dir),
            "output_dir": str(current_cfg.output_dir),
            "aliyun_configured": bool(current_cfg.aliyun.access_key_id and current_cfg.aliyun.access_key_secret),
        }

    return app
