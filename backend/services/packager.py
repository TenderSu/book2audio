"""音频文件的 ZIP 打包。"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Iterable

from ..utils import ensure_dir, get_logger

LOGGER = get_logger(__name__)


def zip_audio_files(audio_files: Iterable[Path], target_zip: Path) -> Path:
    files = [Path(f) for f in audio_files if Path(f).exists()]
    ensure_dir(target_zip.parent)
    with zipfile.ZipFile(target_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    LOGGER.info("音频 ZIP 打包完成：%s (%d 个文件)", target_zip, len(files))
    return target_zip
