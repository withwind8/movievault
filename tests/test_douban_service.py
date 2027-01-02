"""豆瓣同步服务测试：已看记录指纹增量、评分刷新、海报。"""
from __future__ import annotations

from app.db import Store
from app.douban_service import (
    DoubanService, SyncReport, parse_interest, top_fingerprint,
)
from app.http_client import DoubanHTTP


def interest(sid, star=4, comment="", date="2024-01-01", title=None):
    return {
        "subject": {
            "id": sid, "title": title or f"片{sid}", "year": "2000",
            "rating": {"value": 8.0, "count": 100},
            "card_subtitle": "2000 / 日本 / 剧情 / 导演 / 演员",
            "genres": ["剧情"], "pic": {"normal": "https://img/x.jpg"},
            "url": f"https://movie.douban.com/subject/{sid}/",
        },
        "rating": {"star_count": star},
        "comment": comment,
        "create_time": date + " 10:00:00",
        "tags": ["动画"],
    }


def make_service(cfg, store, http):
    # 这些测试专注豆瓣同步逻辑，统一开启 douban（conftest 默认关闭以避免误触网）
    cfg.section("douban")["enabled"] = True
    return DoubanService(cfg, store, http)


def test_top_fingerprint_detects_edit():
    a = [interest("1", 4, "好")]
    b = [interest("1", 5, "好")]
    c = [interest("1", 4, "很好")]
    assert top_fingerprint(a) != top_fingerprint(b)
    assert top_fingerprint(a) != top_fingerprint(c)
    assert top_fingerprint(a) == top_fingerprint([interest("1", 4, "好")])


def test_parse_interest():
    rec = parse_interest(interest("1", 5, "神作", "2023-05-06", "标题"))
    assert rec.subject_id == "1"
    assert rec.my_rating == 5
    assert rec.my_date == "2023-05-06 10:00:00"
    assert rec.comment == "神作"
    assert rec.tags == ["动画"]
    # 兼容只有日期的数据
    raw = interest("2", 4, "", "2023-05-06")
    raw["create_time"] = "2023-05-06"
    assert parse_interest(raw).my_date == "2023-05-06"


def test_sync_watched_no_change_zero_extra_requests(cfg, store, fake_http):
    page = {"total": 1, "interests": [interest("1")]}
    http = fake_http(interests={0: page})
    svc = make_service(cfg, store, http)
    rep = SyncReport()
    svc.sync_watched(rep)
    assert rep.watched_count == 1
    assert ("interests", "done", 0, 50) in http.calls
    # 第二次：指纹一致，只拉第0页，不再翻页
    http.calls.clear()
    rep2 = SyncReport()
    svc.sync_watched(rep2)
    assert rep2.watched_changed is False
    assert http.calls == [("interests", "done", 0, 50)]


def test_sync_watched_detects_add_and_rating_change(cfg, store, fake_http):
    page1 = {"total": 1, "interests": [interest("1", 4, "好")]}
    http = fake_http(interests={0: page1})
    svc = make_service(cfg, store, http)
    svc.sync_watched(SyncReport())
    assert store.get_movie("1").rating == 8.0

    # 修改评分+短评，并新增一部
    page2 = {"total": 2, "interests": [interest("1", 5, "神作"), interest("2", 3, "一般")]}
    http.interests_pages = {0: page2}
    rep = SyncReport()
    svc.sync_watched(rep)
    assert rep.watched_changed is True
    assert rep.watched_added == 1
    assert rep.watched_updated == 1
    assert rep.watched_added_titles == ["片2"]
    assert rep.watched_updated_titles == ["片1"]
    assert store.get_movie("1").rating == 8.0  # 电影元数据不变
    assert store.all_watched()[0].subject_id in {"1", "2"}
    assert store.watched_fingerprints()["1"][0] == 5  # 我的星级已更新


def test_sync_watched_removes_deleted(cfg, store, fake_http):
    http = fake_http(interests={0: {"total": 2, "interests": [interest("1"), interest("2")]}})
    svc = make_service(cfg, store, http)
    svc.sync_watched(SyncReport())
    assert len(store.all_watched()) == 2
    http.interests_pages = {0: {"total": 1, "interests": [interest("1")]}}
    rep = SyncReport()
    svc.sync_watched(rep)
    assert rep.watched_removed == 1
    assert store.all_watched_sids() == {"1"}


def test_interest_to_movie_media_type_and_metadata_sync(cfg, store, fake_http):
    from app.douban_service import interest_to_movie
    tv = interest("31", title="某剧")
    tv["subject"]["subtype"] = "tv"
    tv["subject"]["year"] = "2023"
    tv["subject"]["pubdate"] = ["2024-05-01(中国大陆)", "2023-11-20(美国)"]
    mov = interest_to_movie(tv)
    assert mov.media_type == "tv" and mov.meta_checked is True
    assert mov.release_date == "2023-11-20" and mov.pubdate == "2023-11-20"
    # 豆瓣 pubdate 晚于首映年份（重映/引进）：不直接作为最早上映日期
    late = interest("34", title="机器人总动员")
    late["subject"]["year"] = "2008"
    late["subject"]["pubdate"] = ["2026-08-19(中国大陆)"]
    late_mov = interest_to_movie(late)
    assert late_mov.pubdate == "2026-08-19"
    assert late_mov.release_date == "" and late_mov.release_checked == ""
    # 旧库缺少类型的影片：用 subject_abstract 补齐类型并标记已检查
    store.upsert_movie(__import__("app").models.Movie(subject_id="32", title="旧电影", meta_checked=False))
    http = fake_http(abstracts={"32": {"title": "旧电影", "subtype": "Movie", "is_tv": False}})
    svc = make_service(cfg, store, http)
    rep = SyncReport()
    svc.sync_metadata(rep)
    assert rep.metadata_refreshed == 1
    assert ("abstract", "32") in http.calls
    assert not any(c[0] == "detail" for c in http.calls)
    m = store.get_movie("32")
    assert m.media_type == "movie" and m.meta_checked is True
    # 再次同步不重复请求
    http.calls.clear()
    svc.sync_metadata(rep)
    assert ("abstract", "32") not in http.calls
    # 摘要失败时不标记 checked，留待下次重试
    store.upsert_movie(__import__("app").models.Movie(subject_id="33", title="失败", meta_checked=False))
    rep2 = SyncReport()
    svc.sync_metadata(rep2)
    assert store.get_movie("33").meta_checked is False


def test_metadata_sync_recognizes_tv_from_abstract(cfg, store, fake_http):
    """摘要返回 uppercase TV 时也能识别为剧集，且不请求 rexxar 详情（避免限流）。"""
    from app.models import Movie
    store.upsert_movie(Movie(subject_id="26302614", title="请回答1988", meta_checked=False))
    http = fake_http(abstracts={"26302614": {"title": "请回答1988", "subtype": "TV", "is_tv": True}})
    svc = make_service(cfg, store, http)
    rep = SyncReport()
    svc.sync_metadata(rep)
    assert rep.metadata_refreshed == 1
    mov = store.get_movie("26302614")
    assert mov.media_type == "tv" and mov.meta_checked is True
    assert not any(c[0] == "detail" for c in http.calls)


def test_metadata_sync_pauses_after_consecutive_transient_failures(cfg, store, fake_http):
    """网络/限流类连续失败仍应暂停本次补齐，且不标记已检查，留待下次重试。"""
    from app.models import Movie
    for i in range(6):
        store.upsert_movie(Movie(subject_id=str(100 + i), title=f"片{i}", meta_checked=False))
    http = fake_http(abstracts={})
    svc = make_service(cfg, store, http)
    rep = SyncReport()
    svc.sync_metadata(rep)
    assert rep.metadata_refreshed == 0
    assert any("连续失败" in e for e in rep.errors)
    assert ("abstract", "100") in http.calls and ("abstract", "105") not in http.calls
    assert store.get_movie("100").meta_checked is False


def test_metadata_sync_fills_existing_manual_movie_defaults(cfg, store, fake_http):
    """升级前创建的 manual_entries 影片沿用离线逻辑补齐默认类型（电影）。"""
    from app.models import Movie
    cfg.section("douban")["manual_entries"] = {
        "手工电影.Manual.2020": {"subject_id": "manual_x", "title": "手工电影",
                                  "release_date": "2020-05-06"}
    }
    store.upsert_movie(Movie(subject_id="manual_x", title="手工电影", source="manual"))
    http = fake_http()
    svc = make_service(cfg, store, http)
    rep = SyncReport()
    svc.sync_metadata(rep)
    mov = store.get_movie("manual_x")
    assert mov.media_type == "movie" and mov.meta_checked is True
    assert mov.release_date == "2020-05-06"
    assert http.calls == []


def test_manual_entry_media_type_defaults_movie(tmp_path, cfg, store, fake_http):
    from app.models import LocalFile
    svc = make_service(cfg, store, fake_http())
    data = svc._manual_movie("manual_x", {"subject_id": "manual_x", "title": "手工电影"})
    assert data["media_type"] == "movie" and data["meta_checked"] is True
    data2 = svc._manual_movie("manual_y", {"subject_id": "manual_y", "title": "手工剧",
                                           "media_type": "tv", "release_date": "1999-10-01"})
    assert data2["media_type"] == "tv" and data2["release_date"] == "1999-10-01"


def test_match_local_with_override(cfg, store, fake_http):
    cfg.section("douban")["enabled"] = True
    cfg.section("douban")["id_overrides"] = {"切肤之爱": "1302047"}
    store.upsert_local_file(__import__("app").models.LocalFile(path="切肤之爱.1999.mkv"))
    http = fake_http(abstracts={"1302047": {
        "title": "切肤之爱 Audition(オーディション)", "release_year": "1999",
        "rate": "7.1", "types": ["剧情"], "region": "日本", "directors": ["三池崇史"],
    }})
    svc = make_service(cfg, store, http)
    from app.models import LocalFile
    lf = LocalFile(path="切肤之爱.1999.mkv")
    rep = SyncReport()
    svc.match_local(lf, rep)
    assert lf.subject_id == "1302047"
    assert store.get_movie("1302047").rating == 7.1
    assert ("abstract", "1302047") in http.calls


def test_refresh_ratings_only_local_only(cfg, store, fake_http):
    cfg.section("douban")["enabled"] = True
    store.upsert_movie(__import__("app").models.Movie(subject_id="1", title="片一", rating=8.0))
    store.upsert_movie(__import__("app").models.Movie(subject_id="2", rating=7.0))
    store.upsert_local_file(__import__("app").models.LocalFile(path="a.mp4", subject_id="1"))
    store.upsert_local_file(__import__("app").models.LocalFile(path="b.mp4", subject_id="2"))
    store.upsert_watched(__import__("app").models.WatchedRecord(subject_id="2"))
    http = fake_http(abstracts={"1": {"rate": "8.5", "rating": {"count": 99}}})
    svc = make_service(cfg, store, http)
    rep = SyncReport()
    svc.refresh_ratings(rep, force=True)
    assert rep.ratings_refreshed == 1  # 只刷本地独占的"1"
    assert rep.ratings_changed == 1
    assert "片一 8→8.5" in rep.rating_changes
    assert store.get_movie("1").rating == 8.5
    assert ("abstract", "2") not in http.calls


def test_sync_watched_incomplete_fetch_never_deletes(cfg, store, fake_http):
    """分页抓取不完整（模拟限流）时，绝不删除已存在的记录。"""
    # 先建立 5 条已看记录基线
    base = {"total": 5, "interests": [interest(str(i)) for i in range(1, 6)]}
    http = fake_http(interests={0: base})
    svc = make_service(cfg, store, http)
    svc.sync_watched(SyncReport())
    assert len(store.all_watched()) == 5

    # 第二次：total 报告 20，但只返回 2 条（模拟后续页被限流返回空）
    http.interests_pages = {0: {"total": 20, "interests": [interest("1"), interest("2")]}}
    rep = SyncReport()
    svc.sync_watched(rep)
    # 关键：旧记录一条都不能被删，完成状态也不能被不完整结果覆盖
    assert len(store.all_watched()) == 5
    assert rep.watched_removed == 0
    assert any("仅抓取" in e for e in rep.errors)
    assert store.get_state("watched_total") == "5"
    assert store.get_state("watched_count") == "5"


def test_sync_watched_force_repulls_all_pages(cfg, store, fake_http):
    """强制同步（迁移/手动）必须完整翻页，不能因旧指纹匹配提前停止。"""
    cfg.section("douban")["page_size"] = 2
    p0 = {"total": 4, "interests": [interest("1", date="2024-01-04"), interest("2", date="2024-01-03")]}
    p1 = {"total": 4, "interests": [interest("3", date="2024-01-02"), interest("4", date="2024-01-01")]}
    http = fake_http(interests={0: p0, 2: p1})
    svc = make_service(cfg, store, http)
    svc.sync_watched(SyncReport())
    assert len(store.all_watched()) == 4
    from app.models import WatchedRecord
    # 模拟旧库只保存到天
    for rec in store.all_watched():
        store.upsert_watched(WatchedRecord(subject_id=rec.subject_id, title=rec.title,
                                           my_rating=rec.my_rating, my_date=rec.my_date[:10],
                                           comment=rec.comment, tags=rec.tags))
    http.calls.clear()
    svc.sync_watched(SyncReport(), force=True)
    assert [c for c in http.calls if c[0] == "interests"] == [
        ("interests", "done", 0, 2), ("interests", "done", 2, 2)]
    assert all(len(r.my_date) == 19 for r in store.all_watched())


def test_sync_wish_force_repulls_all_pages(cfg, store, fake_http):
    cfg.section("douban")["page_size"] = 2
    p0 = {"total": 4, "interests": [wish_item("1", "2024-01-04"), wish_item("2", "2024-01-03")]}
    p1 = {"total": 4, "interests": [wish_item("3", "2024-01-02"), wish_item("4", "2024-01-01")]}
    http = fake_http(wish_interests={0: p0, 2: p1})
    svc = make_service(cfg, store, http)
    svc.sync_wish(SyncReport())
    assert len(store.all_wishes()) == 4
    http.calls.clear()
    svc.sync_wish(SyncReport(), force=True)
    assert [c for c in http.calls if c[0] == "interests"] == [
        ("interests", "mark", 0, 2), ("interests", "mark", 2, 2)]


def test_sync_watched_respects_sync_my_rating(cfg, store, fake_http):
    """关闭 sync_my_rating 时不保存我的星级/短评/日期。"""
    cfg.section("douban")["sync_my_rating"] = False
    http = fake_http(interests={0: {"total": 1, "interests": [interest("1", 5, "神作")]}})
    svc = make_service(cfg, store, http)
    svc.sync_watched(SyncReport())
    rec = store.all_watched()[0]
    assert rec.my_rating is None and rec.comment == "" and rec.my_date == ""
    assert store.get_movie("1").rating == 8.0  # 影片豆瓣评分仍正常同步


def wish_item(sid, date="2024-02-03", title=None, comment="", tags=None):
    it = interest(sid, star=0, comment=comment, date=date, title=title or f"想看{sid}")
    it["status"] = "mark"
    it["rating"] = None
    it["tags"] = tags or []
    return it


def test_parse_wish_and_sync_wish_uses_mark_status(cfg, store, fake_http):
    from app.douban_service import parse_wish
    rec = parse_wish(wish_item("11", "2024-02-03", title="想看一"))
    assert rec.subject_id == "11" and rec.title == "想看一"
    assert rec.wish_date == "2024-02-03 10:00:00"

    page = {"total": 1, "interests": [wish_item("11", "2024-02-03", title="想看一")]}
    http = fake_http(wish_interests={0: page})
    svc = make_service(cfg, store, http)
    rep = SyncReport()
    svc.sync_wish(rep)
    assert rep.wish_count == 1 and rep.wish_added == 1
    assert ("interests", "mark", 0, 50) in http.calls
    assert store.all_wishes()[0].subject_id == "11"
    assert store.get_movie("11").title == "想看一"
    # 无变化：只拉第 0 页，不再翻页，不算新增
    http.calls.clear()
    rep2 = SyncReport()
    svc.sync_wish(rep2)
    assert rep2.wish_changed is False
    assert http.calls == [("interests", "mark", 0, 50)]


def test_sync_wish_remove_and_incomplete_guard(cfg, store, fake_http):
    base = {"total": 3, "interests": [wish_item(str(i)) for i in (1, 2, 3)]}
    http = fake_http(wish_interests={0: base})
    svc = make_service(cfg, store, http)
    svc.sync_wish(SyncReport())
    assert len(store.all_wishes()) == 3

    # 抓取不完整时不得误删
    http.wish_pages = {0: {"total": 20, "interests": [wish_item("1")]}}
    rep = SyncReport()
    svc.sync_wish(rep)
    assert len(store.all_wishes()) == 3 and rep.wish_removed == 0
    assert any("想看记录仅抓取" in e for e in rep.errors)
    assert store.get_state("wish_total") == "3"
    assert store.get_state("wish_count") == "3"

    # 完整抓取后删除已移除的想看记录
    http.wish_pages = {0: {"total": 1, "interests": [wish_item("1")]}}
    rep2 = SyncReport()
    svc.sync_wish(rep2)
    assert rep2.wish_removed == 2
    assert store.all_wish_sids() == {"1"}


def test_sync_wish_respects_sync_my_rating(cfg, store, fake_http):
    cfg.section("douban")["sync_my_rating"] = False
    http = fake_http(wish_interests={0: {"total": 1, "interests": [wish_item("1", comment="备注", tags=["动画"])]}})
    svc = make_service(cfg, store, http)
    svc.sync_wish(SyncReport())
    rec = store.all_wishes()[0]
    assert rec.wish_date == "" and rec.comment == "" and rec.tags == []


class _FakeReleaseLookup:
    def __init__(self, result=None, fail=False):
        self.result = result or {}
        self.fail = fail
        self.calls = []

    def lookup(self, sids):
        self.calls.append(list(sids))
        if self.fail:
            return None
        return {sid: self.result[sid] for sid in sids if sid in self.result}


def test_sync_release_dates_fixes_rerelease_and_caches(cfg, store, fake_http):
    """重映日期（晚于首映年）用 Wikidata 最早上映日替换，并缓存避免重复查询。"""
    from app.models import Movie
    store.upsert_movie(Movie(subject_id="2131459", title="机器人总动员", year=2008,
                             pubdate="2026-08-19", release_date="2026-08-19"))
    lookup = _FakeReleaseLookup({"2131459": "2008-06-27"})
    cfg.section("douban")["enabled"] = True
    svc = DoubanService(cfg, store, fake_http(), release_lookup=lookup)
    rep = SyncReport()
    svc.sync_release_dates(rep)
    mov = store.get_movie("2131459")
    assert mov.release_date == "2008-06-27" and mov.release_checked == "2026-08-19"
    assert rep.release_dates_checked == 1 and rep.release_dates_fixed == 1
    # 已核验过同一 pubdate：再次同步不再请求外部源
    rep2 = SyncReport()
    svc.sync_release_dates(rep2)
    assert len(lookup.calls) == 1
    assert rep2.release_dates_checked == 0


def test_sync_release_dates_fallback_and_query_failure(cfg, store, fake_http):
    """外部源无可靠日期时回退年份；查询失败时不写核验标记并下次重试。"""
    from app.models import Movie
    store.upsert_movie(Movie(subject_id="1297223", title="鹿鼎记", year=1992,
                             pubdate="2025-12-05", release_date="2025-12-05"))
    store.upsert_movie(Movie(subject_id="1292722", title="泰坦尼克号", year=1997,
                             pubdate="1998-04-03", release_date="1998-04-03"))
    # 1998 > 1997，晚于首映年 → 需要校正
    lookup = _FakeReleaseLookup({})
    cfg.section("douban")["enabled"] = True
    svc = DoubanService(cfg, store, fake_http(), release_lookup=lookup)
    rep = SyncReport()
    svc.sync_release_dates(rep)
    assert store.get_movie("1297223").release_date == ""
    assert store.get_movie("1297223").release_checked == "2025-12-05"
    assert store.get_movie("1292722").release_date == ""
    # 查询失败：清空错误日期（回退年份），但不标记已核验，留待下次重试
    store.upsert_movie(Movie(subject_id="1292052", title="肖申克的救赎", year=1994,
                             pubdate="2026-08-28", release_date="2026-08-28"))
    failing = _FakeReleaseLookup(fail=True)
    svc2 = DoubanService(cfg, store, fake_http(), release_lookup=failing)
    rep2 = SyncReport()
    svc2.sync_release_dates(rep2)
    mov = store.get_movie("1292052")
    assert mov.release_date == "" and mov.release_checked == ""
    assert any("上映日期校正查询失败" in e for e in rep2.errors)
    # 查到的日期晚于 pubdate 时视为不可信，回退年份
    store.upsert_movie(Movie(subject_id="1291561", title="千与千寻", year=2001,
                             pubdate="2019-06-21", release_date="2019-06-21"))
    svc3 = DoubanService(cfg, store, fake_http(),
                         release_lookup=_FakeReleaseLookup({"1291561": "2020-01-01"}))
    svc3.sync_release_dates(SyncReport())
    assert store.get_movie("1291561").release_date == ""
