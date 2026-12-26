"""MovieVault - 私有电影库服务。

一个可部署在 NAS/Docker 中的轻量服务：扫描本地影片文件、同步豆瓣观影记录、
生成并托管一个可筛选的静态电影网页，并按配置的节奏增量更新。
"""
from __future__ import annotations

import os
from pathlib import Path


def _detect_version() -> str:
    """版本号由 CI 构建镜像时经 MOVIEVAULT_VERSION 注入；本地开发显示 unreleased。"""
    env = (os.environ.get("MOVIEVAULT_VERSION") or "").strip()
    if env:
        return env
    try:
        saved = (Path(__file__).resolve().parent / "version.txt").read_text(encoding="utf-8").strip()
        if saved:
            return saved
    except OSError:
        pass
    return "unreleased"


__version__ = _detect_version()
