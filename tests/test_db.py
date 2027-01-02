"""SQLite 存储层测试。"""
from __future__ import annotations

from app.models import LocalFile, Movie, WatchedRecord, WishRecord


def sample_movie(sid="1", rating=8.0):
    return Movie(subject_id=sid, title=f"电影{sid}", year=2000, rating=rating,
                 genres=["剧情"], countries=["日本"], languages=["日语"])


def test_upsert_and_get_movie(store):
    store.upsert_movie(sample_movie())
    m = store.get_movie("1")
    assert m.title == "电影1"
    assert m.genres == ["剧情"]
    # 再次 upsert 覆盖
    store.upsert_movie(sample_movie(rating=9.0))
    assert store.get_movie("1").rating == 9.0


def test_state_roundtrip(store):
    store.set_state("watched_total", 100)
    store.set_states({"watched_fp": "abc", "x": 1})
    assert store.get_state("watched_total") == "100"
    assert store.get_states()["watched_fp"] == "abc"


def test_local_files_crud(store):
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1", parsed_cn="电影1"))
    store.upsert_local_file(LocalFile(path="b.mkv", subject_id="1"))
    assert store.all_local_paths() == {"a.mp4", "b.mkv"}
    assert store.local_sids() == {"1"}
    store.delete_local_files(["a.mp4"])
    assert store.all_local_paths() == {"b.mkv"}


def test_watched_fingerprints(store):
    store.upsert_watched(WatchedRecord(subject_id="1", my_rating=5, comment="好", tags=["经典"]))
    fps = store.watched_fingerprints()
    assert fps["1"] == (5, "好", ("经典",))


def test_build_movies_view(store):
    store.upsert_movie(sample_movie("1", 8.5))
    store.upsert_movie(sample_movie("2", 7.0))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1", parsed_cn="电影1"))
    store.upsert_watched(WatchedRecord(subject_id="1", my_rating=4))
    store.upsert_watched(WatchedRecord(subject_id="3", my_rating=3))

    rows = {r["subject_id"]: r for r in store.build_movies_view()}
    assert rows["1"]["local"] is True
    assert rows["1"]["watched"] is True
    assert rows["1"]["my_rating"] == 4
    assert rows["1"]["files"] == ["a.mp4"]
    assert "2" not in rows  # 孤立元数据（既无本地也无已看）不展示
    assert rows["3"]["local"] is False and rows["3"]["watched"] is True   # 仅豆瓣记录
    # watched 记录本身带标题时应作为兜底
    store.upsert_watched(WatchedRecord(subject_id="3", title="看过C"))
    assert {r["subject_id"]: r for r in store.build_movies_view()}["3"]["title"] == "看过C"


def test_folders_normalized_and_merged(store):
    store.upsert_movie(sample_movie("1"))
    store.upsert_local_file(LocalFile(path="00000小朋友/A.mp4", subject_id="1", folder="/00000小朋友"))
    store.upsert_local_file(LocalFile(path="00000小朋友/宫崎骏合集/B.mkv", subject_id="1",
                                      folder="/00000小朋友/宫崎骏合集"))
    store.upsert_local_file(LocalFile(path="root.mp4", subject_id="2", folder=""))
    rows = {r["subject_id"]: r for r in store.build_movies_view()}
    assert rows["1"]["folder"] == "00000小朋友"
    assert rows["1"]["folders"] == ["00000小朋友", "00000小朋友/宫崎骏合集"]
    assert rows["2"]["folders"] == [""]


def test_counts(store):
    store.upsert_movie(sample_movie("1"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1"))
    store.upsert_watched(WatchedRecord(subject_id="1"))
    c = store.counts()
    assert c["local_files"] == 1
    assert c["local_movies"] == 1
    assert c["watched"] == 1
    assert c["both"] == 1


def test_refresh_local_stats_and_file_mtime(store):
    store.upsert_movie(sample_movie("1"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1", size=0, mtime=0))
    store.upsert_local_file(LocalFile(path="b.mp4", subject_id="1", size=0, mtime=0))
    store.refresh_local_stats([("a.mp4", 100, 1700000000.0), ("b.mp4", 200, 1700000100.0)])
    rows = {r["subject_id"]: r for r in store.build_movies_view()}
    assert rows["1"]["file_mtime"] == 1700000100.0
    lf = store.all_local_files()[0]
    assert (lf.size, lf.mtime) == (100, 1700000000.0)


def test_year_in_original_title_is_sanitized(store):
    store.upsert_movie(Movie(subject_id="1", title="千与千寻", original_title="2001", year=2001))
    store.upsert_local_file(LocalFile(path="千与千寻.2001.mkv", subject_id="1"))
    row = store.build_movies_view()[0]
    assert row["original_title"] == ""


def test_prune_orphan_movies(store):
    """纠正错配后残留的旧影片记录要能从库中彻底清理。"""
    store.upsert_movie(Movie(subject_id="34951617", title="平安夜", year=2021))
    store.upsert_movie(Movie(subject_id="1407149", title="寂静的夜", year=2002))
    store.upsert_movie(Movie(subject_id="100", title="已看", year=2000))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1407149"))
    store.upsert_watched(WatchedRecord(subject_id="100"))
    assert store.prune_orphan_movies() == ["34951617"]
    assert store.get_movie("34951617") is None
    assert store.get_movie("1407149") is not None
    assert store.get_movie("100") is not None


def test_movie_media_type_persists_and_migrates_old_db(tmp_path):
    import sqlite3
    from app.db import Store
    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.execute(
        "CREATE TABLE movies (subject_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
        "original_title TEXT NOT NULL DEFAULT '', year INTEGER, rating REAL, rating_count INTEGER, "
        "genres TEXT NOT NULL DEFAULT '[]', countries TEXT NOT NULL DEFAULT '[]', "
        "languages TEXT NOT NULL DEFAULT '[]', directors TEXT NOT NULL DEFAULT '[]', "
        "actors TEXT NOT NULL DEFAULT '[]', cover_url TEXT NOT NULL DEFAULT '', "
        "url TEXT NOT NULL DEFAULT '', duration TEXT NOT NULL DEFAULT '', "
        "summary TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'douban', "
        "updated_at TEXT NOT NULL DEFAULT '')"
    )
    conn.execute("INSERT INTO movies(subject_id,title) VALUES('1','旧片')")
    conn.commit(); conn.close()
    s = Store(old)
    old_movie = s.get_movie("1")
    assert old_movie.media_type == "" and old_movie.meta_checked is False
    assert old_movie.release_date == ""
    s.upsert_movie(Movie(subject_id="2", title="新剧", media_type="tv", meta_checked=True,
                         release_date="1999-10-01"))
    assert s.get_movie("2").media_type == "tv" and s.get_movie("2").meta_checked is True
    assert s.get_movie("2").release_date == "1999-10-01"
    # 后续以空日期 upsert 不覆盖已有上映日期
    s.upsert_movie(Movie(subject_id="2", title="新剧", media_type="tv", meta_checked=True))
    assert s.get_movie("2").release_date == "1999-10-01"
    s.close()


def test_build_movies_view_exposes_release_date(store):
    store.upsert_movie(Movie(subject_id="1", title="片", year=1999, release_date="1999-10-01"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1"))
    row = store.build_movies_view()[0]
    assert row["release_date"] == "1999-10-01"


def test_wish_records_and_view(store):
    store.upsert_movie(sample_movie("10", 7.5))
    store.upsert_movie(sample_movie("11", 8.2))
    store.upsert_wish(WishRecord(subject_id="10", title="想看片", wish_date="2024-02-03",
                                 comment="周末看", tags=["科幻"]))
    store.upsert_watched(WatchedRecord(subject_id="11", my_rating=5))
    rows = {r["subject_id"]: r for r in store.build_movies_view()}
    assert rows["10"]["wish"] is True and rows["10"]["watched"] is False
    assert rows["10"]["wish_date"] == "2024-02-03" and rows["10"]["wish_comment"] == "周末看"
    assert rows["10"]["local"] is False
    assert rows["11"]["wish"] is False
    assert store.counts()["wish"] == 1
    # 仅有想看记录的元数据不是孤立数据，不得被清理
    assert store.prune_orphan_movies() == []
    assert store.wish_fingerprints()["10"] == ("2024-02-03", "周末看", ("科幻",))
    store.delete_wishes(["10"])
    assert store.all_wish_sids() == set()
    assert "10" not in {r["subject_id"] for r in store.build_movies_view()}


def test_pubdate_migration_and_release_checked_cache(tmp_path):
    """旧库升级：把原 release_date 还原为 pubdate（手工条目除外），并支持写入校正结果。"""
    import sqlite3
    from app.db import Store
    old = tmp_path / "old_release.db"
    conn = sqlite3.connect(old)
    conn.execute(
        "CREATE TABLE movies (subject_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
        "original_title TEXT NOT NULL DEFAULT '', year INTEGER, rating REAL, rating_count INTEGER, "
        "genres TEXT NOT NULL DEFAULT '[]', countries TEXT NOT NULL DEFAULT '[]', "
        "languages TEXT NOT NULL DEFAULT '[]', directors TEXT NOT NULL DEFAULT '[]', "
        "actors TEXT NOT NULL DEFAULT '[]', cover_url TEXT NOT NULL DEFAULT '', "
        "url TEXT NOT NULL DEFAULT '', duration TEXT NOT NULL DEFAULT '', "
        "summary TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'douban', "
        "updated_at TEXT NOT NULL DEFAULT '', release_date TEXT NOT NULL DEFAULT '')"
    )
    conn.execute("INSERT INTO movies(subject_id,title,year,release_date,source) VALUES('1','重映片',2008,'2026-08-19','douban')")
    conn.execute("INSERT INTO movies(subject_id,title,year,release_date,source) VALUES('2','手工片',1999,'1999-10-01','manual')")
    conn.commit(); conn.close()
    s = Store(old)
    m1, m2 = s.get_movie("1"), s.get_movie("2")
    assert m1.pubdate == "2026-08-19" and m1.release_date == "2026-08-19"
    assert m1.release_checked == ""
    # 手工条目在同步校正阶段按配置跳过，日期保持原值
    assert m2.release_date == "1999-10-01"
    s.set_release_dates([("1", "2008-06-27", "2026-08-19")])
    m1 = s.get_movie("1")
    assert m1.release_date == "2008-06-27" and m1.release_checked == "2026-08-19"
    # 同一 pubdate 再次 upsert 不清空已校正结果；pubdate 变化时才重置核验标记
    s.upsert_movie(Movie(subject_id="1", title="重映片", year=2008, pubdate="2026-08-19",
                         release_date="", release_checked=""))
    m1 = s.get_movie("1")
    assert m1.release_date == "2008-06-27" and m1.release_checked == "2026-08-19"
    s.upsert_movie(Movie(subject_id="1", title="重映片", year=2008, pubdate="2028-01-01",
                         release_date="", release_checked=""))
    m1 = s.get_movie("1")
    assert m1.pubdate == "2028-01-01" and m1.release_checked == ""
    s.close()
