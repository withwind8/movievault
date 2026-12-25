"""统一日志输出测试。"""
import re

from app.logutil import configure, log, timestamp


def test_log_line_has_local_timestamp(capsys):
    log("sync", "测试消息")
    out = capsys.readouterr().out.strip()
    assert re.match(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[sync\] 测试消息$", out)


def test_timestamp_format():
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", timestamp())


def test_configure_level_filters_and_restores(capsys):
    try:
        configure("WARNING")
        log("sync", "debug item", "DEBUG")
        log("sync", "info item")
        assert capsys.readouterr().out == ""
        log("web", "warning item", "WARNING")
        log("web", "error item", "ERROR")
        out = capsys.readouterr().out
        assert "warning item" in out and "error item" in out
        assert "info item" not in out
        configure("bogus")  # 未知级别回退 INFO
        log("sync", "info again")
        assert "info again" in capsys.readouterr().out
    finally:
        configure("INFO")
