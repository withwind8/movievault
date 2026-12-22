"""片名匹配与数据规范化测试。"""
from __future__ import annotations

import pytest

from app.matcher import (
    infer_languages, norm_regions, override_sid, parse_abstract,
    pick_best, score_candidate,
)
from app.scanner import ParsedName


def test_norm_regions():
    assert norm_regions("美国 英国") == ["美国", "英国"]
    assert norm_regions("香港") == ["中国香港"]
    assert norm_regions("台湾 中国 澳门") == ["中国台湾", "中国大陆", "中国澳门"]
    assert norm_regions("") == []


def test_infer_languages():
    assert infer_languages(["日本"])[0] == "日语"
    assert "英语" in infer_languages(["美国", "英国"])
    assert "汉语普通话" in infer_languages([], "某某.国语.1080p.mp4")
    assert infer_languages([]) == ["其他"]


def test_override_sid_longest_first():
    overrides = {"切肤之爱": "1302047", "之爱": "wrong"}
    assert override_sid("切肤之爱.Audition.1999.mkv", overrides) == "1302047"
    assert override_sid("无关键词.mp4", overrides) is None


def test_score_prefers_matching_year():
    parsed = ParsedName(cn="阿拉丁", en="Aladdin", year=1992, display_cn="阿拉丁")
    old = {"id": "1", "title": "阿拉丁", "original_title": "Aladdin", "year": "1992"}
    new = {"id": "2", "title": "阿拉丁", "original_title": "Aladdin", "year": "2019"}
    assert score_candidate(old, parsed) > score_candidate(new, parsed)
    assert pick_best([new, old], parsed)["id"] == "1"


def test_pick_best_empty():
    assert pick_best([], ParsedName("", "", None, "")) is None


def test_parse_abstract_full():
    sub = {
        "title": "千与千寻 千と千尋の神隠し(Spirited Away)",
        "release_year": "2001", "rate": "9.4",
        "rating": {"count": 1000000},
        "types": ["动画", "奇幻"], "region": "日本",
        "directors": ["宫崎骏"], "actors": ["柊瑠美"],
        "duration": "125分钟", "short_comment": {"content": "经典"},
        "cover": "https://img.doubanio.com/x.jpg",
    }
    m = parse_abstract("1291561", sub, filename="千与千寻.2001.mkv")
    assert m["subject_id"] == "1291561"
    assert m["year"] == 2001
    assert m["rating"] == 9.4
    assert m["countries"] == ["日本"]
    assert "日语" in m["languages"]
    assert m["genres"] == ["动画", "奇幻"]
    assert m["url"].endswith("/1291561/")


def test_parse_abstract_bad_rate():
    sub = {"title": "某片", "rate": "暂无", "region": ""}
    m = parse_abstract("1", sub)
    assert m["rating"] is None
    assert m["languages"] == ["其他"]
