"""定时调度器：按配置节奏触发同步（interval 或 cron）。

独立守护线程，避免使用 APScheduler 等第三方依赖。
运行于启动阶段：可选 run_on_start 立即同步一次，随后按 mode 计算下次执行时间。
"""
from __future__ import annotations

import datetime
import threading
from typing import Callable, Optional

from .config import Config
from .logutil import log as log_line


class Scheduler:
    def __init__(self, cfg: Config, job: Callable[[], None], log: Optional[Callable[[str], None]] = None):
        sc = cfg.section("scheduler")
        self.enabled = bool(sc.get("enabled", True))
        self.mode = str(sc.get("mode", "interval"))
        self.interval_hours = float(sc.get("interval_hours", 6))
        self.cron_at = str(sc.get("cron_at", "03:30"))
        self.run_on_start = bool(sc.get("run_on_start", True))
        self.job = job
        # 默认走统一日志（行首带本地时间）；测试或嵌入时可注入自定义回调
        self.log = log or (lambda msg: log_line("scheduler", msg))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _next_delay(self) -> float:
        if self.mode == "cron":
            hh, mm = (int(x) for x in self.cron_at.split(":"))
            now = datetime.datetime.now()
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if target <= now:
                target += datetime.timedelta(days=1)
            return max(1.0, (target - now).total_seconds())
        return max(60.0, self.interval_hours * 3600)

    def _loop(self) -> None:
        if self.run_on_start:
            self._safe_run()
        while not self._stop.is_set():
            delay = self._next_delay()
            self.log(f"下次同步 {delay / 3600:.1f} 小时后")
            if self._stop.wait(timeout=delay):
                break
            self._safe_run()

    def _safe_run(self) -> None:
        try:
            self.log("开始同步")
            self.job()
        except Exception as exc:  # noqa: BLE001
            self.log(f"同步异常: {exc!r}")

    def start(self) -> None:
        if not self.enabled:
            self.log("已禁用")
            return
        self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
