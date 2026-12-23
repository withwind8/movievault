"""SQLite 存储层测试。"""
from __future__ import annotations

from app.models import LocalFile, Movie, WatchedRecord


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
    assert rows["2"]["local"] is False and rows["2"]["watched"] is False  # 仅元数据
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
    row = store.build_movies_view()[0]
    assert row["original_title"] == ""
