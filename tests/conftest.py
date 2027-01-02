"""pytest 公共夹具：临时配置、临时 Store、mock HTTP 客户端。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# 保证从项目根运行时能 import app
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Config  # noqa: E402
from app.db import Store  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    """最小可用配置（douban 关闭，避免任何真实网络）。"""
    data = tmp_path / "data"
    data.mkdir()
    return Config({
        "library": {
            "paths": [str(tmp_path)],
            "video_extensions": [".mp4", ".mkv"],
            "exclude_dirs": ["posters", "movie-vault"],
            "scan_on_start": False,
        },
        "douban": {
            "enabled": False, "user_id": "YOUR_DOUBAN_UID", "nickname": "测试", "status": "done",
            "page_size": 50, "sync_my_rating": True, "id_overrides": {},
        },
        "storage": {
            "data_dir": str(data), "sqlite_name": "test.db",
            "poster_dir": str(data / "posters"), "poster_url_prefix": "/posters/",
        },
        "server": {"host": "127.0.0.1", "port": 18080, "page_title": "测试片库",
                   "page_subtitle": "", "api_token": "secret", "public_base_url": ""},
        "scheduler": {"enabled": False, "mode": "interval", "interval_hours": 6,
                      "cron_at": "03:30", "run_on_start": False,
                      "rating_refresh_days": 7, "rebuild_after_sync": True},
        "network": {"timeout": 5, "retries": 2, "request_delay": 0, "delay_jitter": 0,
                    "backoff_base": 0.01, "circuit_threshold": 3, "circuit_cooldown": 0.01,
                    "poster_workers": 2, "user_agents": []},
        "notifier": {"enabled": False, "webhook_path": "/api/notify",
                     "debounce_seconds": 0.1, "notify_token": ""},
        # 默认不启用访问密码（与内置默认一致），需要登录的测试会覆盖 password
        "auth": {"password": "", "session_days": 7, "cookie_secure": False,
                 "max_failed_attempts": 5, "lockout_seconds": 300},
        "logging": {"level": "INFO", "file": ""},
    })


@pytest.fixture
def store(cfg):
    s = Store(Path(cfg.section("storage")["data_dir"]) / "test.db")
    yield s
    s.close()


# 带 WebP 魔数的假海报数据，贴近真实下载内容
FAKE_POSTER = b"RIFF\x10\x00\x00\x00WEBPVP8 \x04\x00\x00\x00" + b"x" * 1000


class FakeHTTP:
    """可编排的假 HTTP 客户端：按预设返回值响应，不触网。"""

    def __init__(self, *, interests=None, wish_interests=None, abstracts=None, searches=None,
                 poster=None, details=None):
        self.interests_pages = interests or {}
        self.wish_pages = wish_interests or {}
        self.abstracts = abstracts or {}
        self.searches = searches or {}
        self.details = details or {}
        self.poster_data = poster if poster is not None else FAKE_POSTER
        self.calls = []

    def interests(self, user_id, status, start, count):
        self.calls.append(("interests", status, start, count))
        if status == "mark":
            if start in self.wish_pages:
                return self.wish_pages[start]
            return self.interests_pages.get(start) if not self.wish_pages else None
        return self.interests_pages.get(start)

    def abstract(self, sid):
        self.calls.append(("abstract", sid))
        return self.abstracts.get(sid)

    def rexxar_search(self, query):
        self.calls.append(("search", query))
        return self.searches.get(query, [])

    def movie_detail(self, sid):
        self.calls.append(("detail", sid))
        return self.details.get(sid)

    def poster_bytes(self, url):
        self.calls.append(("poster", url))
        return self.poster_data or None

    def tmdb_search_poster(self, title, year, api_key, size="w500"):
        self.calls.append(("tmdb", title, year))
        return ""


@pytest.fixture
def fake_http():
    return FakeHTTP
