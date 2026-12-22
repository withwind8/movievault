"""MovieVault CLI 入口。

用法（python -m app）：
  serve                启动 Web 服务 + 定时调度（Docker 默认命令）
  sync [--force]       执行一次同步后退出
  check                只检测本地文件增删（不联网、不改动）
  render               只用现有数据重建网页（零网络）
  migrate --site DIR   从旧版 .movie_site 迁移数据到 SQLite
  init-config          生成 config.example.yaml 的副本 config.yaml
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from . import __version__
from .config import Config, load_config
from .db import Store
from .douban_service import DoubanService
from .http_client import DoubanHTTP
from .renderer import Renderer
from .scanner import diff_files, scan_paths
from .scheduler import Scheduler
from .server import WebServer
from .sync import SyncEngine


def build_app(cfg: Config):
    """组装各组件（依赖注入中心）。"""
    st = cfg.section("storage")
    data_dir = Path(str(st.get("data_dir", "/data"))).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / str(st.get("sqlite_name", "library.db")))
    http = DoubanHTTP(cfg)
    douban = DoubanService(cfg, store, http)
    # 海报路径在渲染时动态取（避免每次同步后重建对象）
    class LazyRenderer:
        def __init__(self):
            self._impl = None
        def _get(self) -> Renderer:
            if self._impl is None:
                self._impl = Renderer(cfg, store, douban.local_poster_paths())
            return self._impl
        def render(self):
            return self._get().render()
        def data_json(self):
            return self._get().data_json()
        @property
        def output_path(self):
            return self._get().output_path
    renderer = LazyRenderer()
    engine = SyncEngine(cfg, store, http, douban, renderer)  # type: ignore[arg-type]
    return store, douban, renderer, engine


def cmd_serve(cfg: Config) -> int:
    store, douban, renderer, engine = build_app(cfg)
    # 渲染一次，保证服务启动即有页面（即使首次同步尚未完成）
    renderer.render()
    scheduler = Scheduler(cfg, lambda: engine.run(force=False))
    scheduler.start()
    server = WebServer(cfg, engine, renderer)  # type: ignore[arg-type]
    try:
        server.serve_forever()
    finally:
        scheduler.stop()
        store.close()
    return 0


def cmd_sync(cfg: Config, force: bool) -> int:
    store, douban, renderer, engine = build_app(cfg)
    outcome = engine.run(force=force)
    print(json.dumps(outcome.report.as_dict(), ensure_ascii=False, indent=2))
    store.close()
    return 0 if outcome.ok else 1


def cmd_check(cfg: Config) -> int:
    store, _, _, _ = build_app(cfg)
    lib = cfg.section("library")
    current = scan_paths(lib.get("paths", []), lib.get("video_extensions", []), lib.get("exclude_dirs", []), stat=False)
    added, removed = diff_files(current, store.all_local_paths())
    print(f"本地视频 {len(current)} 个 | 新增 {len(added)} | 删除 {len(removed)}")
    for p in added:
        print("  +", p)
    for p in removed:
        print("  -", p)
    store.close()
    return 0


def cmd_render(cfg: Config) -> int:
    store, douban, renderer, _ = build_app(cfg)
    # 刷新海报路径映射
    renderer._impl = Renderer(cfg, store, douban.local_poster_paths())
    out = renderer.render()
    print(f"已生成 {out}")
    store.close()
    return 0


def cmd_migrate(cfg: Config, site: str) -> int:
    from .migrate import migrate
    store, douban, _, _ = build_app(cfg)
    stats = migrate(site, store, cfg.section("storage").get("poster_dir", "/data/posters"))
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    store.close()
    return 0


def cmd_init_config() -> int:
    src = Path(__file__).parent.parent / "config.example.yaml"
    dst = Path("config.yaml")
    if dst.exists():
        print("config.yaml 已存在，未覆盖")
        return 0
    shutil.copy2(src, dst)
    print(f"已生成 {dst}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="movievault", description=f"MovieVault v{__version__}")
    parser.add_argument("--config", help="配置文件路径（默认 config.yaml，可用 MOVIEVAULT_CONFIG）")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="启动 Web 服务 + 定时调度")
    p_sync = sub.add_parser("sync", help="执行一次同步")
    p_sync.add_argument("--force", action="store_true", help="强制全量刷新已看与评分")
    sub.add_parser("check", help="只检测本地文件增删（不联网）")
    sub.add_parser("render", help="只用现有数据重建网页")
    p_mig = sub.add_parser("migrate", help="从旧版 .movie_site 迁移")
    p_mig.add_argument("--site", required=True, help="旧 .movie_site 目录路径")
    sub.add_parser("init-config", help="生成 config.yaml 示例")
    args = parser.parse_args(argv)
    cmd = args.command or "serve"

    if cmd == "init-config":
        return cmd_init_config()
    cfg = load_config(args.config)
    return {
        "serve": lambda: cmd_serve(cfg),
        "sync": lambda: cmd_sync(cfg, getattr(args, "force", False)),
        "check": lambda: cmd_check(cfg),
        "render": lambda: cmd_render(cfg),
        "migrate": lambda: cmd_migrate(cfg, args.site),
    }[cmd]()


if __name__ == "__main__":
    sys.exit(main())
