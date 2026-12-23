"""同步引擎摘要日志测试（网络全部 mock）。"""
from __future__ import annotations

from app.douban_service import DoubanService
from app.sync import SyncEngine


class DummyRenderer:
    def __init__(self):
        self.rendered = 0

    def render(self):
        self.rendered += 1
        return None


def _engine(cfg, store, fake_http, logs):
    http = fake_http()
    douban = DoubanService(cfg, store, http)
    renderer = DummyRenderer()
    return SyncEngine(cfg, store, http, douban, renderer, log=logs.append), renderer


def test_sync_logs_no_change(cfg, store, fake_http):
    logs = []
    engine, renderer = _engine(cfg, store, fake_http, logs)
    outcome = engine.run()
    assert outcome.ok
    assert renderer.rendered == 1
    assert any("无变化" in line and "本地 0 部" in line for line in logs)


def test_sync_logs_local_added(cfg, store, fake_http, tmp_path):
    (tmp_path / "New.Movie.2020.mp4").write_bytes(b"x")
    logs = []
    engine, _ = _engine(cfg, store, fake_http, logs)
    outcome = engine.run()
    assert outcome.ok
    joined = "\n".join(logs)
    assert "本地新增1" in joined
    assert "New.Movie.2020.mp4" in joined
    assert "页面已重建" in joined
    assert outcome.report.errors  # 未匹配属于提示
    assert any("提示" in line for line in logs)
