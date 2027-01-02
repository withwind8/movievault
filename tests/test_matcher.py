"""片名匹配与数据规范化测试。"""
from __future__ import annotations

import pytest

from app.matcher import (
    infer_languages, is_plausible_candidate, manual_entry_for_path, norm_regions,
    normalize_media_type, override_sid, parse_abstract, parse_release_date, pick_best,
    poster_download_url, score_candidate,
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


def test_strict_match_rejects_substring_and_year_mismatch():
    """「大同.Datong.2015」绝不能错配「天下大同」(2012 纪录片)。"""
    parsed = ParsedName(cn="大同", en="Datong", year=2015, display_cn="大同")
    wrong = {"id": "10759922", "title": "天下大同\u200e", "year": "2012"}
    assert not is_plausible_candidate(wrong, parsed)
    assert pick_best([wrong], parsed) is None
    # 同名但年份相差 3 年同样拒绝
    assert not is_plausible_candidate({"id": "x", "title": "大同", "year": "2012"}, parsed)
    # 完全一致 / 带副标题的同年候选应通过
    assert is_plausible_candidate({"id": "y", "title": "大同", "year": "2015"}, parsed)
    assert is_plausible_candidate({"id": "z", "title": "大同：中国市长", "year": "2015"}, parsed)


def test_manual_entry_for_path_longest_key():
    entries = {
        "大同": {"subject_id": "manual_short"},
        "大同.Datong.2015": {"subject_id": "manual_datong_2015", "title": "大同"},
    }
    assert manual_entry_for_path("大同.Datong.2015.1080p.mp4", entries)["subject_id"] == "manual_datong_2015"
    assert manual_entry_for_path("其他.mp4", entries) is None


def test_normalize_media_type_and_abstract_subtype():
    assert normalize_media_type("Movie", False) == "movie"
    assert normalize_media_type("TV", None) == "tv"
    assert normalize_media_type(None, True) == "tv"
    assert normalize_media_type(None, False) == "movie"
    assert normalize_media_type("", None) == ""
    m = parse_abstract("1", {"title": "某剧", "release_year": "2024", "subtype": "TV", "is_tv": True})
    assert m["media_type"] == "tv" and m["meta_checked"] is False
    m2 = parse_abstract("2", {"title": "某电影", "release_year": "2024", "subtype": "Movie", "is_tv": False})
    assert m2["media_type"] == "movie"


def test_parse_release_date_picks_earliest():
    """上映日期解析：支持带地区后缀的字符串/列表，多个日期取最早。"""
    assert parse_release_date("1998-04-03(中国大陆)") == "1998-04-03"
    assert parse_release_date(["1998-04-03(中国大陆)", "1997-12-19(美国)"]) == "1997-12-19"
    assert parse_release_date("2001-02-30(无效)") == ""
    assert parse_release_date(None) == "" and parse_release_date([]) == ""
    m = parse_abstract("3", {"title": "某片", "release_year": "1998",
                             "pubdate": ["1998-04-03(中国大陆)", "1997-12-19(美国)"]})
    assert m["release_date"] == "1997-12-19"


def test_is_late_release_and_initial_release_fields():
    from app.matcher import initial_release_fields, is_late_release
    assert is_late_release("2026-08-19", 2008) is True
    assert is_late_release("2008-06-27", 2008) is False
    assert is_late_release("2007-12-01", 2008) is False
    assert is_late_release("", 2008) is False
    assert initial_release_fields("2026-08-19", 2008) == ("", "")
    assert initial_release_fields("2008-06-27", 2008) == ("2008-06-27", "2008-06-27")
    m = parse_abstract("4", {"title": "重映片", "release_year": "2008",
                             "pubdate": ["2026-08-19(中国大陆)"]})
    assert m["pubdate"] == "2026-08-19" and m["release_date"] == "" and m["release_checked"] == ""


def test_poster_download_url_keeps_external_links():
    """外链海报不得被当作豆瓣 CDN 改写扩展名。"""
    assert poster_download_url("https://img9.doubanio.com/view/photo/l/public/p1.jpg") == \
        "https://img9.doubanio.com/view/photo/l/public/p1.webp"
    assert poster_download_url("https://img3.doubanio.com/view/photo/m_ratio_poster/public/p1.jpg") == \
        "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p1.webp"
    assert poster_download_url("https://image.tmdb.org/t/p/w500/abc.jpg") == \
        "https://image.tmdb.org/t/p/w500/abc.jpg"
    assert poster_download_url("https://upload.wikimedia.org/wikipedia/en/b/bb/The_Chinese_Mayor.png") == \
        "https://upload.wikimedia.org/wikipedia/en/b/bb/The_Chinese_Mayor.png"
    assert poster_download_url("https://movie.douban.com/photos/photo/2196695849/") == \
        "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p2196695849.webp"
