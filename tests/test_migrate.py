"""旧数据迁移测试。"""
from __future__ import annotations

import json

from app.migrate import migrate


def test_migrate_from_legacy(cfg, store, tmp_path):
    site = tmp_path / ".movie_site"
    site.mkdir()
    posters = tmp_path / "posters"
    posters.mkdir()
    (posters / "123.webp").write_bytes(b"x" * 1000)

    parsed = [
        {"file": "./A.1999.1080p.mp4", "folder": "", "cn": "电影A", "en": "A", "year": 1999, "display_cn": "电影A"},
        {"file": "./B.2000.mkv", "folder": "", "cn": "电影B", "en": "B", "year": 2000, "display_cn": "电影B"},
    ]
    (site / "parsed.json").write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
    ids = [
        {"i": 1, "file": "./A.1999.1080p.mp4", "id": "123", "title": "电影A", "sub_title": "A", "year": "1999"},
        {"i": 2, "file": "./B.2000.mkv", "id": "", "title": "", "sub_title": "", "year": "2000"},
    ]
    (site / "all_ids.json").write_text(json.dumps(ids, ensure_ascii=False), encoding="utf-8")
    (site / "details.jsonl").write_text(
        json.dumps({"i": 1, "file": "./A.1999.1080p.mp4", "id": "123", "title": "电影A", "year": 1999,
                    "rating": 8.5, "genres": ["剧情"], "countries": ["日本"], "languages": ["日语"],
                    "directors": [], "actors": [], "cover": "https://img/x.jpg", "url": ""}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    watched = [{"id": "999", "title": "看过C", "year": 2010, "rating": 9.0, "countries": ["美国"],
                "genres": ["剧情"], "languages": [], "directors": [], "actors": [],
                "cover": "", "url": "", "my_rating": 5, "my_date": "2024-01-01", "comment": "", "tags": []}]
    (site / "watched.json").write_text(json.dumps(watched, ensure_ascii=False), encoding="utf-8")
    (site / "state.json").write_text(json.dumps({"watched_total": 1, "watched_fp": "abc"}), encoding="utf-8")

    poster_dir = cfg.section("storage")["poster_dir"]
    stats = migrate(site, store, poster_dir)

    assert stats["local_files"] == 2
    assert stats["movies"] == 2  # A(本地) + 999(仅已看)
    assert stats["watched"] == 1
    assert stats["posters"] == 1
    assert store.get_movie("123").rating == 8.5
    assert store.get_movie("999").title == "看过C"
    assert store.get_state("watched_fp") == "abc"
    assert store.all_local_paths() == {"A.1999.1080p.mp4", "B.2000.mkv"}
