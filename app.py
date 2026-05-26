"""book2audio 本地服务启动入口。

直接运行：
    python app.py

然后访问：
    http://localhost:8000
"""

from __future__ import annotations

import uvicorn

from backend.app_factory import create_app
from backend.config import get_config

app = create_app()


def main() -> None:
    cfg = get_config()
    uvicorn.run(
        "app:app",
        host=cfg.server.host,
        port=cfg.server.port,
        reload=cfg.server.reload,
    )


if __name__ == "__main__":
    main()
