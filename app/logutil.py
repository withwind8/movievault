"""统一日志输出工具。

每行日志自带本地时间（由容器 TZ 决定，例如 Asia/Shanghai）。部分容器管理
界面（如群晖 Container Manager）会把 Docker 日志元数据时间戳按 UTC 展示，
导致界面时间列偏移；日志内容中的本地时间可用于对照，以行内时间为准。
"""
from __future__ import annotations

import time


def timestamp() -> str:
    """当前本地时间（秒精度）。"""
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(tag: str, message: str) -> None:
    """输出一行带本地时间的日志到 stdout（Docker 默认采集 stdout）。"""
    print(f"[{timestamp()}] [{tag}] {message}", flush=True)
