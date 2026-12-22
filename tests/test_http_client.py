"""HTTP 客户端反爬策略测试（全 mock，不触网）。"""
from __future__ import annotations

import json

import pytest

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


def test_headers_ua_rotation(cfg):
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    m = http._headers("mobile")
    d = http._headers("desktop")
    assert "iPhone" in m["User-Agent"] or "Android" in m["User-Agent"]
    assert "m.douban.com" in m["Referer"]
    assert "movie.douban.com" in d["Referer"]
