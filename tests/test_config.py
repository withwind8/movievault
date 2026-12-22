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
