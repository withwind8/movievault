"""统一日志输出测试。"""
import re

from app.logutil import log, timestamp


def test_log_line_has_local_timestamp(capsys):
    log("sync", "测试消息")
    out = capsys.readouterr().out.strip()
    assert re.match(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[sync\] 测试消息$", out)


def test_timestamp_format():
    assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", timestamp())
