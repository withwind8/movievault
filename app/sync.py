"""同步编排器：把本地扫描、豆瓣同步、海报、网页重建串成一次原子化流程。

提供同步锁（同一时刻只允许一个同步任务运行），供调度器、Web API、通知钩子共用。
每次同步结束后输出一行摘要日志，简述本次更新了什么。
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import Config
from .db import Store, now_str
from .douban_service import DoubanService, SyncReport
from .http_client import DoubanHTTP
from .logutil import log as log_line
from .renderer import Renderer
from .scanner import diff_files, scan_paths

# 一次性迁移标记：早期版本只保存到天的记录时间；升级后首次线上同步强制全量重拉
# 已看与想看记录，回填精确到秒的时间戳（旧日期格式仍可正常参与排序）。
# v2：修复 v1 因旧指纹提前停止仅重拉前两页、未完整回填的问题。
TIME_PRECISION_VERSION = "2"
# 元数据补齐的迁移版本：版本变化时强制重拉一次已看/想看，并重查本地独占影片详情
# v2：补充上映日期（release_date）解析
# v3：完整重拉已看/想看以覆盖全部影片类型与上映日期
# v4：补齐改用 subject_abstract 获取类型，修复 rexxar 详情批量请求触发 IP 限流
META_VERSION = "4"


@dataclass
class SyncOutcome:
    ok: bool
    report: SyncReport


class SyncEngine:
    """同步入口，线程安全。"""

    def __init__(self, cfg: Config, store: Store, http: DoubanHTTP,
                 douban: DoubanService, renderer: Renderer,
                 log: Optional[Callable[[str], None]] = None):
        self.cfg = cfg
        self.store = store
        self.http = http
        self.douban = douban
        self.renderer = renderer
        self._log_line = log or (lambda msg: log_line("sync", msg))
        self._lock = threading.Lock()
        self._running = False
        self._last_outcome: Optional[SyncOutcome] = None

    @property
    def running(self) -> bool:
        return self._running

    def status(self) -> Dict[str, Any]:
        state = self.store.get_states()
        return {
            "running": self._running,
            "last_sync": state.get("last_sync", ""),
            "watched_count": state.get("watched_count", ""),
            "wish_count": state.get("wish_count", ""),
            "watched_last_sync": state.get("watched_last_sync", ""),
            "counts": self.store.counts(),
            "last_report": self._last_outcome.report.as_dict() if self._last_outcome else None,
        }

    @staticmethod
    def _brief(items: List[str], limit: int = 3) -> str:
        """日志里的名称列表：超过 limit 项时截断为「等N项」。"""
        if len(items) <= limit:
            return "、".join(items)
        return "、".join(items[:limit]) + f" 等{len(items)}项"

    def _log_outcome(self, report: SyncReport, elapsed: float, rebuilt: bool, *, ok: bool,
                     mode: str = "all", force: bool = False) -> None:
        parts: List[str] = []
        if report.local_added:
            names = [os.path.basename(p) for p in report.local_added]
            parts.append(f"本地新增{len(names)}（{self._brief(names)}）")
        if report.local_removed:
            names = [os.path.basename(p) for p in report.local_removed]
            parts.append(f"本地移除{len(names)}（{self._brief(names)}）")
        if report.local_rematched:
            parts.append(f"纠正匹配{len(report.local_rematched)}（{self._brief(report.local_rematched)}）")
        if report.watched_added:
            parts.append(f"已看新增{report.watched_added}（{self._brief(report.watched_added_titles)}）")
        if report.watched_updated:
            parts.append(f"已看修改{report.watched_updated}（{self._brief(report.watched_updated_titles)}）")
        if report.watched_removed:
            parts.append(f"已看移除{report.watched_removed}（{self._brief(report.watched_removed_titles)}）")
        if report.wish_added:
            parts.append(f"想看新增{report.wish_added}（{self._brief(report.wish_added_titles)}）")
        if report.wish_updated:
            parts.append(f"想看修改{report.wish_updated}（{self._brief(report.wish_updated_titles)}）")
        if report.wish_removed:
            parts.append(f"想看移除{report.wish_removed}（{self._brief(report.wish_removed_titles)}）")
        if report.ratings_changed:
            parts.append(f"评分变化{report.ratings_changed}（{self._brief(report.rating_changes)}）")
        if report.metadata_refreshed:
            parts.append(f"元数据补齐{report.metadata_refreshed}")
        if report.release_dates_fixed:
            parts.append(f"上映日期校正{report.release_dates_fixed}")
        if report.posters_resolved:
            parts.append(f"海报地址补齐{report.posters_resolved}")
        if report.posters_downloaded:
            parts.append(f"海报新增{report.posters_downloaded}")
        if report.orphans_removed:
            parts.append(f"清理孤立元数据{len(report.orphans_removed)}")
        if rebuilt and parts:
            parts.append("页面已重建")
        counts = self.store.counts()
        head = "同步完成" if ok else "同步失败"
        detail = "；".join(parts) if parts else "无变化"
        stages = " ".join(f"{k}={v:.1f}s" for k, v in report.stages.items())
        self._log_line(
            f"{head}（{elapsed:.1f}s, mode={mode}, force={force}）: {detail} | "
            f"本地 {counts['local_files']} 部 / 已看 {counts['watched']} 条 | 阶段 {stages}"
        )
        if report.errors:
            self._log_line(f"提示 {len(report.errors)} 条: {self._brief(report.errors, 2)}")

    def _prune_orphans(self, report: SyncReport) -> None:
        sids = self.store.prune_orphan_movies()
        if not sids:
            return
        poster_dir = Path(str(self.cfg.section("storage").get("poster_dir", "/data/posters")))
        for sid in sids:
            try:
                (poster_dir / f"{sid}.webp").unlink(missing_ok=True)
            except OSError:
                pass
        report.orphans_removed = sids
        self._log_line(f"清理孤立元数据 {len(sids)} 条（{self._brief(sids)}）")

    def run(self, *, force: bool = False, rebuild: Optional[bool] = None,
            mode: str = "all") -> SyncOutcome:
        """执行一次同步。

        mode:
          all     - 本地扫描 + 豆瓣已看/评分 + 全库海报 + 重建（默认）
          local   - 仅本地文件扫描、匹配与统计刷新 + 本地影片海报补齐 + 重建
          online  - 仅豆瓣已看/评分与全库海报 + 重建（跳过本地扫描）
          posters - 仅补齐全库缺失海报 + 重建
        force=True 时强制全量刷新已看与评分。
        各阶段耗时逐行写入日志，并汇总到 report.stages，方便定位慢步骤。
        """
        if mode not in ("all", "local", "online", "posters"):
            return SyncOutcome(ok=False, report=SyncReport(errors=[f"未知同步模式: {mode}"]))
        if not self._lock.acquire(blocking=False):
            return SyncOutcome(ok=False, report=SyncReport(errors=["同步正在进行中"]))
        self._running = True
        t0 = time.monotonic()
        stage_start = t0
        rebuilt = False
        report = SyncReport(started_at=now_str())

        def mark(name: str) -> None:
            nonlocal stage_start
            now = time.monotonic()
            dt = now - stage_start
            report.stages[name] = round(dt, 2)
            self._log_line(f"阶段完成: {name} {dt:.1f}s (mode={mode})")
            stage_start = now

        self._log_line(f"同步开始(mode={mode}, force={force})")
        try:
            do_local = mode in ("all", "local")
            do_online = mode in ("all", "online")
            local_count: Optional[int] = None

            if do_local:
                lib = self.cfg.section("library")
                # 1) 本地文件扫描（零网络）
                current = scan_paths(
                    lib.get("paths", []), lib.get("video_extensions", []), lib.get("exclude_dirs", []),
                )
                local_count = len(current)
                mark("本地扫描")
                known = self.store.all_local_paths()
                added, removed = diff_files(current, known)
                report.local_added = added
                report.local_removed = removed
                if removed:
                    self.store.delete_local_files(removed)
                for path in added:
                    lf = current[path]
                    self.douban.match_local(lf, report)
                    self.store.upsert_local_file(lf)
                mark("本地匹配")
                # 已存在文件也刷新 size/mtime（供「本地文件时间」排序使用），不重复走豆瓣匹配
                unchanged = sorted(set(current) - set(added))
                self.store.refresh_local_stats([(p, current[p].size, current[p].mtime) for p in unchanged])
                # id_overrides 变更立即纠正已有文件的错配
                self.douban.reconcile_overrides(report)
                mark("本地统计与覆盖纠正")

            # 2) 豆瓣已看 + 想看 + 评分（增量）
            time_migrate = False
            meta_migrate = False
            if do_online:
                time_migrate = self.store.get_state("time_precision_version", "") != TIME_PRECISION_VERSION
                meta_migrate = self.store.get_state("meta_version", "") != META_VERSION
                if meta_migrate:
                    self.store.reset_meta_checked()
                force_online = force or time_migrate or meta_migrate
                self.douban.sync_watched(report, force=force_online)
                mark("豆瓣已看")
                self.douban.sync_wish(report, force=force_online)
                mark("豆瓣想看")
                self.douban.sync_metadata(report)
                mark("元数据补齐")
                self.douban.sync_release_dates(report)
                mark("上映日期校正")
                self.douban.refresh_ratings(report, force=force)
                mark("豆瓣评分")
            elif do_local:
                # 「仅同步本地」也顺手补齐旧库中缺少类型/上映日期的影片
                self.douban.sync_metadata(report)
                mark("元数据补齐")
                self.douban.sync_release_dates(report)
                mark("上映日期校正")

            # 3) 海报（只补缺失）；local 模式也补本地影片的海报，避免新片无图
            self.douban.sync_posters(report, local_only=(mode == "local"))
            mark("海报补齐")

            # 4) 清理孤立元数据（既无本地文件又无已看记录，如纠错后残留的旧错配条目）
            self._prune_orphans(report)
            mark("孤立清理")

            # 5) 重建网页
            do_rebuild = rebuild
            if do_rebuild is None:
                do_rebuild = bool(self.cfg.section("scheduler").get("rebuild_after_sync", True))
            if do_rebuild:
                self.renderer.render()
                rebuilt = True
                mark("页面重建")

            states = {"last_sync": now_str()}
            if local_count is not None:
                states["local_files"] = local_count
            # 已看/想看未完整抓取时不能把迁移标记为完成，否则下次同步不会再补拉
            pull_incomplete = any(
                marker in err
                for err in report.errors
                for marker in ("无法获取已看记录", "已看记录仅抓取",
                               "无法获取想看记录", "想看记录仅抓取")
            )
            if do_online and not pull_incomplete:
                if time_migrate:
                    states["time_precision_version"] = TIME_PRECISION_VERSION
                if meta_migrate:
                    states["meta_version"] = META_VERSION
            self.store.set_states(states)
            report.finished_at = now_str()
            outcome = SyncOutcome(ok=True, report=report)
            self._last_outcome = outcome
            self._log_outcome(report, time.monotonic() - t0, rebuilt, ok=True, mode=mode, force=force)
            return outcome
        except Exception as exc:  # noqa: BLE001 - 保证任何异常都记录且不锁死
            report.errors.append(f"同步异常: {exc!r}")
            report.finished_at = now_str()
            outcome = SyncOutcome(ok=False, report=report)
            self._last_outcome = outcome
            self._log_outcome(report, time.monotonic() - t0, rebuilt, ok=False, mode=mode, force=force)
            return outcome
        finally:
            self._running = False
            self._lock.release()
