"""文件名解析与文件扫描测试。"""
from __future__ import annotations

import os

import pytest

from app.scanner import (
    diff_files, extract_year, normalize_rel, parse_filename, scan_paths,
)


@pytest.mark.parametrize("name,year", [
    ("肖申克的救赎 The.Shawshank.Redemption.1994.1080p.BluRay.x264", 1994),
    ("20世纪的乡愁20th.Century.Nostalgia.1997.1080p.WEBRip", 1997),
    ("与象同行.March.of.The.Elephants2022.2160p.WEB-DL", 2022),
    ("无年份电影.1080p.BluRay", None),
])
def test_extract_year(name, year):
    assert extract_year(name) == year


@pytest.mark.parametrize("name,cn,en", [
    ("东京奏鸣曲Tokyo.Sonata.2008.1080p.BluRay.x264", "东京奏鸣曲", "Tokyo Sonata"),
    ("小黄人与大怪兽Minions.2015.1080p", "小黄人与大怪兽", "Minions"),
    ("Aladdin.1992.1080p.BluRay.x264.AAC", "", "Aladdin"),
    ("哆啦A梦：伴我同行.Doraemon.2014", "哆啦A梦：伴我同行", "Doraemon"),
])
def test_parse_filename(name, cn, en):
    p = parse_filename(name)
    assert p.cn == cn, (name, p.cn)
    assert p.en == en, (name, p.en)


def test_normalize_rel():
    assert normalize_rel("./a/b\\c.mp4") == "a/b/c.mp4"
    assert normalize_rel("a//b.mp4") == "a//b.mp4"


def test_scan_paths_and_diff(tmp_path):
    root = tmp_path / "movies"
    root.mkdir()
    (root / "A.1999.1080p.mp4").write_bytes(b"x")
    (root / "B.2001.720p.mkv").write_bytes(b"x")
    (root / "notes.txt").write_bytes(b"x")
    skip = root / "posters"
    skip.mkdir()
    (skip / "C.2002.mp4").write_bytes(b"x")

    found = scan_paths([root], [".mp4", ".mkv"], ["posters"])
    assert set(found) == {"A.1999.1080p.mp4", "B.2001.720p.mkv"}
    assert found["A.1999.1080p.mp4"].parsed_year == 1999
    assert found["A.1999.1080p.mp4"].parsed_cn == ""

    added, removed = diff_files(found, {"A.1999.1080p.mp4", "old.mp4"})
    assert added == ["B.2001.720p.mkv"]
    assert removed == ["old.mp4"]


def test_scan_multiple_roots(tmp_path):
    r1, r2 = tmp_path / "a", tmp_path / "b"
    r1.mkdir(); r2.mkdir()
    (r1 / "X.2000.mp4").write_bytes(b"x")
    (r2 / "Y.2000.mp4").write_bytes(b"x")
    found = scan_paths([r1, r2], [".mp4"], [])
    assert set(found) == {"X.2000.mp4", "Y.2000.mp4"}
