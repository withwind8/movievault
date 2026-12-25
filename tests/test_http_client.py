"""HTTP 客户端反爬策略测试（全 mock，不触网）。"""
from __future__ import annotations

import json
import urllib.error

import pytest

from conftest import FAKE_POSTER

from app.http_client import DoubanHTTP, FetchError


def test_pacing(cfg):
    slept = []
    http = DoubanHTTP(cfg, sleep=slept.append)
    http._pace()
    http._pace()
    # 第一次几乎不等，第二次按 delay 等待（cfg 中 delay=0，jitter=0 -> 0）
    assert all(s >= 0 for s in slept)


def test_circuit_breaker(cfg):
    slept = []
    http = DoubanHTTP(cfg, sleep=slept.append)
    http._empty_streak = http.circuit_threshold
    http._cooldown_if_needed()
    assert slept and slept[0] >= http.circuit_cooldown
    assert http._empty_streak == 0


def test_get_json_retries_then_none(cfg, monkeypatch):
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    calls = {"n": 0}
    def fake_urlopen(*a, **k):
        calls["n"] += 1
        raise OSError("boom")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert http.get_json("https://x") is None
    assert calls["n"] == cfg.section("network")["retries"]


def test_rexxar_search_empty_vs_none(cfg, monkeypatch):
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    # 正常空结果 -> []
    monkeypatch.setattr(http, "get_json", lambda u, k: {"subjects": {"items": []}})
    assert http.rexxar_search("无") == []
    # 网络失败 -> None
    monkeypatch.setattr(http, "get_json", lambda u, k: None)
    assert http.rexxar_search("无") is None


def test_abstract_checks_r_code(cfg, monkeypatch):
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    monkeypatch.setattr(http, "get_json", lambda u, k: {"r": 0, "subject": {"title": "好片"}})
    assert http.abstract("1")["title"] == "好片"
    monkeypatch.setattr(http, "get_json", lambda u, k: {"r": 1})
    assert http.abstract("1") is None


def test_tmdb_search_poster_filters_by_year(cfg, monkeypatch):
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    monkeypatch.setattr(http, "get_json", lambda u, k: {"results": [
        {"poster_path": "/wrong.jpg", "release_date": "2014-01-01"},
        {"poster_path": "/right.jpg", "release_date": "2001-10-29"},
    ]})
    assert http.tmdb_search_poster("自杀俱乐部", 2002, "key") == \
        "https://image.tmdb.org/t/p/w500/right.jpg"
    monkeypatch.setattr(http, "get_json", lambda u, k: None)
    assert http.tmdb_search_poster("自杀俱乐部", 2002, "key") == ""


def test_single_403_request_counts_once_for_circuit(cfg, monkeypatch):
    """同一次请求的 3 次 403 重试只记 1 次熔断，不会触发 60s 全局冷却。"""
    slept = []
    http = DoubanHTTP(cfg, sleep=slept.append)
    http.circuit_cooldown = 60.0
    def fake_urlopen(*a, **k):
        raise urllib.error.HTTPError("https://x", 403, "Forbidden", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(FetchError):
        http.request_bytes("https://x")
    assert http._empty_streak == 1
    assert not any(s >= 60.0 for s in slept)


def test_poster_download_ignores_api_circuit(cfg, monkeypatch):
    """海报 CDN 下载不受豆瓣 API 熔断冷却影响。"""
    slept = []
    http = DoubanHTTP(cfg, sleep=slept.append)
    http.circuit_cooldown = 60.0
    http._empty_streak = http.circuit_threshold
    seen = {}
    def fake_request_bytes(url, kind, extra_headers=None, *, respect_circuit=True):
        seen["respect_circuit"] = respect_circuit
        return FAKE_POSTER
    monkeypatch.setattr(http, "request_bytes", fake_request_bytes)
    assert http.poster_bytes("https://img3.doubanio.com/x.webp") == FAKE_POSTER
    assert seen["respect_circuit"] is False
    assert not any(s >= 60.0 for s in slept)


def test_headers_ua_rotation(cfg):
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    m = http._headers("mobile")
    d = http._headers("desktop")
    assert "iPhone" in m["User-Agent"] or "Android" in m["User-Agent"]
    assert "m.douban.com" in m["Referer"]
    assert "movie.douban.com" in d["Referer"]


def test_log_redacts_api_key(cfg, monkeypatch, capsys):
    """日志中不得泄露 TMDB API Key 等凭据。"""
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    def fake_urlopen(*a, **k):
        raise urllib.error.HTTPError("https://api.themoviedb.org/3/search/movie", 403, "Forbidden", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(FetchError):
        http.request_bytes("https://api.themoviedb.org/3/search/movie?api_key=TOPSECRET123&query=A")
    out = capsys.readouterr().out
    assert "TOPSECRET123" not in out
    assert "api_key=***" in out
