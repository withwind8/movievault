"""配置加载与校验测试。"""
from __future__ import annotations

import os

import pytest

from app.config import Config, ConfigError, _coerce, _deep_merge, load_config, validate


def test_deep_merge_keeps_defaults():
    base = {"a": {"x": 1, "y": 2}, "b": 3}
    out = _deep_merge(base, {"a": {"y": 9}})
    assert out == {"a": {"x": 1, "y": 9}, "b": 3}
    assert base == {"a": {"x": 1, "y": 2}, "b": 3}  # 不修改入参


@pytest.mark.parametrize("raw,expected", [
    ("true", True), ("False", False), ("1", True), ("0", False),
    ("42", 42), ("3.5", 3.5), ("hello", "hello"),
    ("[a, b, c]", ["a", "b", "c"]),
])
def test_coerce(raw, expected):
    assert _coerce(raw) == expected


def test_section_attribute_access(cfg):
    assert cfg.server.port == 18080
    assert cfg.library.paths  # 非空路径列表
    assert cfg.section("douban")["user_id"] == "YOUR_DOUBAN_UID"
    with pytest.raises(AttributeError):
        cfg.no_such_section


def test_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("MOVIEVAULT_SERVER_PORT", "9999")
    monkeypatch.setenv("MOVIEVAULT_DOUBAN_USER_ID", "12345")
    monkeypatch.setenv("MOVIEVAULT_SCHEDULER_ENABLED", "false")
    c = load_config(tmp_path / "missing.yaml")
    assert c.server.port == 9999
    assert c.douban.user_id == "12345"
    assert c.scheduler.enabled is False


def test_env_interpolation(monkeypatch, tmp_path):
    monkeypatch.setenv("MY_MOVIES_PATH", "/mnt/movies")
    p = tmp_path / "c.yaml"
    p.write_text(
        "library:\n  paths: [\"${MY_MOVIES_PATH}\"]\ndouban:\n  user_id: '1'\n",
        encoding="utf-8",
    )
    c = load_config(p)
    assert c.library.paths == ["/mnt/movies"]


def test_validate_rejects_bad_port():
    c = Config({"server": {"port": 99999}, "scheduler": {"mode": "interval"},
                "network": {}, "douban": {"enabled": False}})
    with pytest.raises(ConfigError):
        validate(c)


def test_validate_requires_user_id():
    c = Config({"server": {"port": 8080}, "scheduler": {"mode": "interval"},
                "network": {}, "douban": {"enabled": True, "user_id": ""}})
    with pytest.raises(ConfigError):
        validate(c)


def test_validate_cron_format():
    c = Config({"server": {"port": 8080}, "scheduler": {"mode": "cron", "cron_at": "25:99"},
                "network": {}, "douban": {"enabled": False}})
    with pytest.raises(ConfigError):
        validate(c)


def test_auth_defaults_and_env_override(monkeypatch, tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("douban:\n  enabled: false\n", encoding="utf-8")
    c = load_config(p)
    assert c.auth.password == ""
    assert c.auth.session_days == 7
    assert c.auth.cookie_secure is False
    assert c.auth.max_failed_attempts == 5
    assert c.auth.lockout_seconds == 300

    monkeypatch.setenv("MOVIEVAULT_AUTH_PASSWORD", "123456")  # 纯数字密码必须保持字符串
    monkeypatch.setenv("MOVIEVAULT_AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("MOVIEVAULT_AUTH_SESSION_DAYS", "3")
    c2 = load_config(p)
    assert c2.auth.password == "123456"
    assert c2.auth.cookie_secure is True
    assert c2.auth.session_days == 3


@pytest.mark.parametrize("auth", [
    {"session_days": 0},
    {"max_failed_attempts": 0},
    {"lockout_seconds": -1},
])
def test_validate_rejects_bad_auth_settings(auth):
    c = Config({"server": {"port": 8080}, "scheduler": {"mode": "interval"},
                "network": {}, "douban": {"enabled": False}, "auth": auth})
    with pytest.raises(ConfigError):
        validate(c)


@pytest.mark.parametrize("manual", [
    {"k": "not-a-dict"},
    {"k": {"subject_id": "12345"}},           # 纯数字会与豆瓣 ID 冲突
    {"k": {"subject_id": "bad/id"}},
    {"k1": {"subject_id": "manual_a"}, "k2": {"subject_id": "manual_a"}},
])
def test_validate_rejects_invalid_manual_entries(manual):
    c = Config({"server": {"port": 8080}, "scheduler": {"mode": "interval"},
                "network": {}, "douban": {"enabled": False, "manual_entries": manual}})
    with pytest.raises(ConfigError):
        validate(c)


def test_validate_accepts_manual_entries_and_poster_overrides():
    c = Config({"server": {"port": 8080}, "scheduler": {"mode": "interval"},
                "network": {}, "logging": {"level": "DEBUG"},
                "douban": {"enabled": False,
                           "manual_entries": {"大同": {"subject_id": "manual_datong_2015"}},
                           "poster_overrides": {"1302047": "/data/manual_posters/1302047.jpg"}}})
    validate(c)


@pytest.mark.parametrize("patch", [
    {"douban": {"poster_overrides": {"bad/id": "/x.jpg"}}},
    {"douban": {"poster_overrides": {"1302047": ""}}},
    {"network": {"poster_workers": 0}},
    {"network": {"circuit_threshold": 0}},
    {"network": {"retries": 0}},
    {"logging": {"level": "TRACE"}},
])
def test_validate_rejects_invalid_network_override_and_logging(patch):
    c = Config({"server": {"port": 8080}, "scheduler": {"mode": "interval"},
                "network": {}, "douban": {"enabled": False}, **patch})
    with pytest.raises(ConfigError):
        validate(c)
