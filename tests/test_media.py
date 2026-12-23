"""媒体定位、字幕发现/转换与 Range 解析测试。"""
from __future__ import annotations

import os

import pytest

from app.media import (
    RangeError,
    ass_to_vtt,
    decode_subtitle_bytes,
    discover_subtitles,
    guess_video_mime,
    list_subtitles,
    parse_range,
    resolve_subtitle,
    safe_local_path,
    srt_to_vtt,
    subtitle_to_vtt,
)


# ------------------------------ Range --------------------------------------
@pytest.mark.parametrize("header,size,expected", [
    ("bytes=0-99", 1000, (0, 99)),
    ("bytes=100-", 1000, (100, 999)),
    ("bytes=-100", 1000, (900, 999)),
    ("bytes=0-9999", 1000, (0, 999)),
    ("bytes=0-0", 1000, (0, 0)),
    ("bytes=999-", 1000, (999, 999)),
    ("bytes=-5000", 1000, (0, 999)),
    (None, 1000, None),
    ("", 1000, None),
    ("items=0-10", 1000, None),
    ("bytes=0-10, 20-30", 1000, None),  # 多段回退为 200 全量
])
def test_parse_range_valid(header, size, expected):
    assert parse_range(header, size) == expected


@pytest.mark.parametrize("header,size", [
    ("bytes=1000-", 1000),
    ("bytes=5-2", 1000),
    ("bytes=abc-def", 1000),
    ("bytes=-0", 1000),
    ("bytes=-", 1000),
    ("bytes=abc", 1000),
    ("bytes=0-", 0),
])
def test_parse_range_invalid(header, size):
    with pytest.raises(RangeError):
        parse_range(header, size)


# ------------------------------ 安全路径 -----------------------------------
def test_safe_local_path_resolves_existing_file(tmp_path):
    movie = tmp_path / "sub" / "film.mp4"
    movie.parent.mkdir()
    movie.write_bytes(b"data")
    assert safe_local_path([str(tmp_path)], "sub/film.mp4") == movie.resolve()


@pytest.mark.parametrize("rel", [
    "../outside.mp4", "sub/../../outside.mp4", "/etc/passwd", "C:\\Windows\\win.ini",
    "", "..", "sub/../film.mp4",
])
def test_safe_local_path_rejects_traversal(tmp_path, rel):
    outside = tmp_path.parent / "outside.mp4"
    outside.write_bytes(b"secret")
    root = tmp_path / "lib"
    root.mkdir()
    (root / "film.mp4").write_bytes(b"ok")
    assert safe_local_path([str(root)], rel) is None


def test_safe_local_path_rejects_symlink_escape(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"secret")
    link = root / "link.mp4"
    try:
        os.symlink(secret, link)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不支持创建符号链接")
    assert safe_local_path([str(root)], "link.mp4") is None
    # 库内正常软链接（仍指向库内）允许
    real = root / "real.mp4"
    real.write_bytes(b"ok")
    inner = root / "inner.mp4"
    os.symlink(real, inner)
    assert safe_local_path([str(root)], "inner.mp4") == real.resolve()


def test_safe_local_path_missing_file_or_root(tmp_path):
    assert safe_local_path([str(tmp_path)], "nope.mp4") is None
    assert safe_local_path([str(tmp_path / "missing")], "nope.mp4") is None
    assert safe_local_path([], "a.mp4") is None


def test_guess_video_mime():
    assert guess_video_mime("a.MP4") == "video/mp4"
    assert guess_video_mime("a.mkv") == "video/x-matroska"
    assert guess_video_mime("a.webm") == "video/webm"
    assert guess_video_mime("a.unknown") == "application/octet-stream"


# ------------------------------ 字幕发现 -----------------------------------
def test_discover_subtitles_and_labels(tmp_path):
    video = tmp_path / "My Film (2020).mkv"
    video.write_bytes(b"v")
    for name in ["My Film (2020).srt", "My Film (2020).zh.srt", "My Film (2020).en.ass",
                 "Other Film.zh.srt", "My Film (2021).zh.srt"]:
        (tmp_path / name).write_bytes(b"x")
    subs = discover_subtitles(video)
    labels = [(s.label, s.lang, s.path.name) for s in subs]
    assert labels == [
        ("默认字幕", "und", "My Film (2020).srt"),
        ("中文", "zh", "My Film (2020).zh.srt"),
        ("English", "en", "My Film (2020).en.ass"),
    ]
    listed = list_subtitles(video)
    assert listed == [
        {"index": 0, "label": "默认字幕", "lang": "und"},
        {"index": 1, "label": "中文", "lang": "zh"},
        {"index": 2, "label": "English", "lang": "en"},
    ]
    assert resolve_subtitle(video, 1).name == "My Film (2020).zh.srt"
    assert resolve_subtitle(video, 9) is None
    assert resolve_subtitle(tmp_path / "none.mp4", 0) is None


def test_discover_subtitles_duplicate_language_and_cache(tmp_path):
    video = tmp_path / "film.mp4"
    video.write_bytes(b"v")
    (tmp_path / "film.chs.srt").write_bytes(b"x")
    (tmp_path / "film.zh-Hans.srt").write_bytes(b"x")
    cache = {}
    subs = discover_subtitles(video, cache)
    assert [s.label for s in subs] == ["中文", "中文 (2)"]
    assert str(tmp_path) in cache  # 目录列举被缓存
    # 目录内容变化但缓存未失效时仍用缓存（渲染内的一致性）
    (tmp_path / "film.en.srt").write_bytes(b"x")
    assert len(discover_subtitles(video, cache)) == 2


# ------------------------------ 字幕转换 -----------------------------------
def test_decode_subtitle_bytes_variants():
    assert decode_subtitle_bytes("你好".encode("utf-8-sig")) == "你好"
    assert decode_subtitle_bytes("中文字幕".encode("gb18030")) == "中文字幕"
    assert decode_subtitle_bytes("subtitle".encode("utf-16")) == "subtitle"
    assert decode_subtitle_bytes(b"\x81\xff\xfe")  # 无法解码时替换字符也返回文本


def test_srt_to_vtt():
    srt = (
        "1\r\n00:00:01,000 --> 00:00:04,000\r\nHello <font color=\"#fff\">world</font>\r\n\r\n"
        "2\r\n00:00:05,500 --> 00:00:07,250 X1:10 X2:20\r\nLine 1\r\nLine 2\r\n\r\n"
        "3\r\nbad time line\r\nignored\r\n"
    )
    vtt = srt_to_vtt(srt)
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:01.000 --> 00:00:04.000" in vtt
    assert "Hello world" in vtt and "<font" not in vtt
    assert "00:00:05.500 --> 00:00:07.250" in vtt
    assert "Line 1\nLine 2" in vtt
    assert "ignored" not in vtt
    assert "1\r" not in vtt


def test_srt_to_vtt_short_timestamps_and_empty_body():
    srt = "00:01,000 --> 00:02,500\nno index cue\n\n10\n00:00:03,000 --> 00:00:04,000\n"
    vtt = srt_to_vtt(srt)
    assert "00:00:01.000 --> 00:00:02.500" in vtt
    assert "no index cue" in vtt
    assert "00:00:03.000" not in vtt  # 空正文 cue 跳过


def test_ass_to_vtt():
    ass = (
        "[Script Info]\nTitle: x\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname\nStyle: Default,Arial\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:04.50,Default,,0,0,0,,{\\an8}第一行\\N第二行\n"
        "Dialogue: 0,0:00:05.00,0:00:06.00,Default,,0,0,0,,{\\i1}Plain{\\i0}\\htext\n"
        "Comment: 0,0:00:07.00,0:00:08.00,Default,,0,0,0,,ignored\n"
        "Dialogue: 0,bad,0:00:09.00,Default,,0,0,0,,skip\n"
    )
    vtt = ass_to_vtt(ass)
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:01.000 --> 00:00:04.500" in vtt
    assert "第一行\n第二行" in vtt
    assert "00:00:05.000 --> 00:00:06.000" in vtt
    assert "Plain text" in vtt
    assert "ignored" not in vtt and "skip" not in vtt
    assert "\\N" not in vtt and "{" not in vtt


def test_subtitle_to_vtt_dispatch():
    assert subtitle_to_vtt(b"WEBVTT\n\n00:00.000 --> 00:01.000\nhi\n", ".vtt").startswith("WEBVTT")
    assert "00:00:01.000" in subtitle_to_vtt(b"1\n00:00:01,000 --> 00:00:02,000\nhi\n", ".srt")
    ass = b"[Events]\nFormat: Layer, Start, End, Text\nDialogue: 0,0:00:01.00,0:00:02.00,hi\n"
    assert "hi" in subtitle_to_vtt(ass, ".ass")
