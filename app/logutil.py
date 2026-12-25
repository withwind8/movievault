"""统一日志输出工具。

每行日志自带本地时间（由容器 TZ 决定，例如 Asia/Shanghai）。部分容器管理
界面会把 Docker 日志元数据时间戳按 UTC 展示，导致界面时间列偏移；日志内容
中的本地时间可用于对照，以行内时间为准。

日志级别由 ``logging.level`` 配置决定（启动时调用 ``configure()``），默认 INFO。
"""
from __future__ import annotations

import time
from typing import Dict

_LEVELS: Dict[str, int] = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
_current_level = _LEVELS["INFO"]


def configure(level: str) -> None:
    """设置全局最低输出级别；未知值回退到 INFO。"""
    global _current_level
    _current_level = _LEVELS.get(str(level or "").strip().upper(), _LEVELS["INFO"])


def timestamp() -> str:
    """当前本地时间（秒精度）。"""
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(tag: str, message: str, level: str = "INFO") -> None:
    """按级别输出一行带本地时间的日志到 stdout（Docker 默认采集 stdout）。"""
    threshold = _LEVELS.get(str(level).strip().upper(), _LEVELS["INFO"])
    if threshold < _current_level:
        return
    print(f"[{timestamp()}] [{tag}] {message}", flush=True)
