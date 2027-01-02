"""同步引擎摘要日志测试（网络全部 mock）。"""
from __future__ import annotations

from conftest import FAKE_POSTER

from app.douban_service import DoubanService, SyncReport
from app.models import LocalFile, Movie
from app.sync import SyncEngine


class DummyRenderer:
    def __init__(self):
        self.rendered = 0

    def render(self):
        self.rendered += 1
        return None


def _engine(cfg, store, fake_http, logs):
    http = fake_http()
    douban = DoubanService(cfg, store, http)
    renderer = DummyRenderer()
    return SyncEngine(cfg, store, http, douban, renderer, log=logs.append), renderer


def test_precise_time_migration_refreshes_interests_once(cfg, store, fake_http):
    """升级后首次线上同步强制重拉已看/想看，回填精确到秒的记录时间。"""
    from app.models import WatchedRecord
    from app.douban_service import top_fingerprint
    cfg.section("douban")["enabled"] = True
    item = {
        "subject": {"id": "1", "title": "片1", "year": "2000", "rating": {"value": 8.0, "count": 10},
                    "pic": {"normal": "https://img/x.jpg"}},
        "rating": {"star_count": 4}, "comment": "", "create_time": "2024-01-03 09:08:07", "tags": [],
    }
    page = {"total": 1, "interests": [item]}
    store.upsert_movie(Movie(subject_id="1", title="片1"))
    store.upsert_watched(WatchedRecord(subject_id="1", my_date="2024-01-03"))
    store.set_states({"watched_total": 1, "watched_fp": top_fingerprint([item]),
                      "wish_total": 0, "wish_fp": ""})
    http = fake_http(interests={0: page}, wish_interests={0: {"total": 0, "interests": []}})
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http), DummyRenderer())

    outcome = engine.run(mode="online")
    assert outcome.ok
    assert store.all_watched()[0].my_date == "2024-01-03 09:08:07"
    assert store.get_state("time_precision_version") == "2"
    assert store.get_state("meta_version") == "4"
    assert ("interests", "done", 0, 50) in http.calls
    assert ("interests", "mark", 0, 50) in http.calls


def test_partial_watch_pull_does_not_mark_migration_done(cfg, store, fake_http):
    """抓取不完整时不得写入迁移版本，下一次同步必须继续补拉。"""
    from app.models import WatchedRecord
    cfg.section("douban")["enabled"] = True
    item = {
        "subject": {"id": "1", "title": "片1", "year": "2000", "rating": {"value": 8.0, "count": 10},
                    "pic": {"normal": "https://img/x.jpg"}},
        "rating": {"star_count": 4}, "comment": "", "create_time": "2024-01-03 09:08:07", "tags": [],
    }
    store.upsert_movie(Movie(subject_id="1", title="片1"))
    store.upsert_watched(WatchedRecord(subject_id="1", my_date="2024-01-03"))
    http = fake_http(interests={0: {"total": 20, "interests": [item]}},
                     wish_interests={0: {"total": 0, "interests": []}})
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http), DummyRenderer())
    outcome = engine.run(mode="online")
    assert outcome.ok
    assert any("已看记录仅抓取" in e for e in outcome.report.errors)
    assert store.get_state("time_precision_version", "") == ""
    assert store.get_state("meta_version", "") == ""
    assert store.get_state("watched_total", "") == ""


def test_sync_metadata_stage_fills_media_type_for_existing_movie(cfg, store, fake_http):
    """升级后线上同步自动用摘要补旧影片的媒体类型，不再批量请求 rexxar 详情。"""
    from app.models import LocalFile
    cfg.section("douban")["enabled"] = True
    store.upsert_movie(Movie(subject_id="55", title="旧剧",
                             cover_url="https://img3.doubanio.com/view/photo/s_ratio_poster/public/p1.webp"))
    store.upsert_local_file(LocalFile(path="old_tv.mkv", subject_id="55"))
    http = fake_http(interests={0: {"total": 0, "interests": []}},
                     wish_interests={0: {"total": 0, "interests": []}},
                     abstracts={"55": {"title": "旧剧", "subtype": "TV", "is_tv": True,
                                       "release_year": "2020"}})
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http), DummyRenderer())
    outcome = engine.run(mode="online")
    assert outcome.ok
    assert outcome.report.metadata_refreshed == 1
    mov = store.get_movie("55")
    assert mov.media_type == "tv" and mov.meta_checked is True
    assert not any(c[0] == "detail" for c in http.calls)
    assert store.get_state("meta_version") == "4"


def test_sync_logs_no_change(cfg, store, fake_http):
    logs = []
    engine, renderer = _engine(cfg, store, fake_http, logs)
    outcome = engine.run()
    assert outcome.ok
    assert renderer.rendered == 1
    assert any("无变化" in line and "本地 0 部" in line for line in logs)


def test_sync_logs_local_added(cfg, store, fake_http, tmp_path):
    (tmp_path / "New.Movie.2020.mp4").write_bytes(b"x")
    logs = []
    engine, _ = _engine(cfg, store, fake_http, logs)
    outcome = engine.run()
    assert outcome.ok
    joined = "\n".join(logs)
    assert "本地新增1" in joined
    assert "New.Movie.2020.mp4" in joined
    assert "页面已重建" in joined
    assert outcome.report.errors  # 未匹配属于提示
    assert any("提示" in line for line in logs)


def test_reconcile_overrides_fixes_wrong_match(cfg, store, fake_http):
    """新增/修改 id_overrides 后，已有本地文件的错配立即纠正，且绝不再走搜索。"""
    fname = "平安夜.Silent.Night.2002.1080p.WEBRip.x264-RARBG.mp4"
    cfg.section("douban")["id_overrides"] = {"平安夜.Silent.Night.2002": "1407149"}
    store.upsert_movie(Movie(subject_id="34951617", title="平安夜", year=2021))
    store.upsert_local_file(LocalFile(path=fname, subject_id="34951617"))

    http = fake_http(abstracts={
        "1407149": {"title": "寂静的夜 Silent Night (2002)", "release_year": "2002",
                    "rate": "7.6", "types": ["剧情", "恐怖"], "region": "英国"},
    })
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.reconcile_overrides(report)

    assert store.all_local_files()[0].subject_id == "1407149"
    mov = store.get_movie("1407149")
    assert mov.title == "寂静的夜" and mov.year == 2002
    assert report.local_rematched and "1407149" in report.local_rematched[0]
    assert not any(call[0] == "search" for call in http.calls)


def test_sync_posters_resolves_missing_cover_url(cfg, store, fake_http):
    """subject_abstract 无 cover 时，用 rexxar 详情补取地址并写入海报。"""
    url = "https://img3.doubanio.com/view/photo/m_ratio_poster/public/p1.jpg"
    http = fake_http(details={"1302047": {"id": "1302047", "cover_url": url}},
                     poster=FAKE_POSTER)
    store.upsert_movie(Movie(subject_id="1302047", title="切肤之爱", cover_url=""))
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.sync_posters(report)

    assert report.posters_resolved == 1
    assert report.posters_downloaded == 1
    assert store.get_movie("1302047").cover_url == "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p1.webp"
    poster = cfg.section("storage")["poster_dir"] + "/1302047.webp"
    with open(poster, "rb") as f:
        assert f.read() == FAKE_POSTER
    assert any(call[0] == "poster" and "s_ratio_poster" in call[1] and call[1].endswith(".webp")
               for call in http.calls)


def test_photo_page_cover_url_is_fixed_and_html_poster_redownloaded(cfg, store, fake_http):
    """历史把豆瓣照片页当图片地址、落盘 HTML 的情况要能自动修复。"""
    from pathlib import Path
    page = "https://movie.douban.com/photos/photo/2196695849/"
    expected = "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p2196695849.webp"
    poster = Path(cfg.section("storage")["poster_dir"]) / "1432146.webp"
    poster.parent.mkdir(parents=True, exist_ok=True)
    poster.write_bytes(b"<!DOCTYPE html>\n<html>poster page</html>" + b"x" * 2000)
    store.upsert_movie(Movie(subject_id="1432146", title="钢铁侠", cover_url=page))
    http = fake_http(poster=FAKE_POSTER)
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.sync_posters(report)

    assert store.get_movie("1432146").cover_url == expected
    assert report.posters_resolved == 1
    assert report.posters_downloaded == 1
    assert poster.read_bytes() == FAKE_POSTER
    assert any(call[0] == "poster" and call[1] == expected for call in http.calls)


def test_html_poster_page_yields_exact_media_image_url(cfg, store, fake_http):
    """历史 HTML 照片页里有精确 CDN 主图地址时优先使用（含 imgN 节点）。"""
    from pathlib import Path
    page = "https://movie.douban.com/photos/photo/916263375/"
    media = "https://img9.doubanio.com/view/photo/l/public/p916263375.jpg"
    expected = "https://img9.doubanio.com/view/photo/l/public/p916263375.webp"
    poster = Path(cfg.section("storage")["poster_dir"]) / "1866475.webp"
    poster.parent.mkdir(parents=True, exist_ok=True)
    poster.write_bytes(
        f'<!DOCTYPE html><html><img class="media" src="{media}"></html>'.encode() + b"x" * 2000
    )
    store.upsert_movie(Movie(subject_id="1866475", title="无敌浩克", cover_url=page))
    http = fake_http(poster=FAKE_POSTER)
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.sync_posters(report)

    assert store.get_movie("1866475").cover_url == expected
    assert report.posters_downloaded == 1
    assert any(call[0] == "poster" and call[1] == expected for call in http.calls)


def test_webp_download_falls_back_to_jpg(cfg, store, fake_http):
    """豆瓣图片无 webp 变体时回退 jpg，并校验真实图片魔数。"""
    from pathlib import Path
    from app.http_client import is_image_bytes
    url = "https://img9.doubanio.com/view/photo/l/public/p916263375.webp"
    jpg = b"\xff\xd8\xff\xe0" + b"x" * 1000
    store.upsert_movie(Movie(subject_id="1866475", title="无敌浩克", cover_url=url))
    http = fake_http(poster=b"<!DOCTYPE html><html>not found</html>" + b"x" * 1000)
    urls = []

    def poster_bytes(u):
        urls.append(u)
        return jpg if u.endswith(".jpg") else http.poster_data

    http.poster_bytes = poster_bytes
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.sync_posters(report)
    assert report.posters_downloaded == 1
    assert urls[-1] == url[:-5] + ".jpg"
    data = (Path(cfg.section("storage")["poster_dir"]) / "1866475.webp").read_bytes()
    assert is_image_bytes(data, min_bytes=1) and data == jpg


def test_cover_url_written_back_after_poster_download(cfg, store, fake_http):
    """海报落盘后第一时间回写 cover_url，避免数据库字段仍为空。"""
    url = "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p9.webp"
    store.upsert_movie(Movie(subject_id="9", title="测试", cover_url=url))
    http = fake_http(poster=FAKE_POSTER)
    original = http.poster_bytes

    def poster_bytes(u):
        store.set_cover_url("9", "")  # 模拟下载前数据库 cover_url 为空
        return original(u)

    http.poster_bytes = poster_bytes
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.sync_posters(report)
    assert report.posters_downloaded == 1
    assert store.get_movie("9").cover_url == url


def test_html_response_is_never_saved_as_poster(cfg, store, fake_http):
    """豆瓣返回 HTML 错误页时不落盘，避免浏览器解码失败。"""
    from pathlib import Path
    url = "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p1.webp"
    store.upsert_movie(Movie(subject_id="1", title="测试", cover_url=url))
    http = fake_http(poster=b"<!DOCTYPE html>\n<html lang=\"zh-CN\">" + b"x" * 2000)
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.sync_posters(report)
    assert report.posters_downloaded == 0
    assert not (Path(cfg.section("storage")["poster_dir"]) / "1.webp").exists()


def test_match_local_fills_cover_url_from_detail(cfg, store, fake_http, tmp_path):
    """本地新增影片匹配成功后，立刻用 rexxar 详情补真实海报地址。"""
    from app.models import LocalFile
    fname = "Iron.Man.2008.mp4"
    (tmp_path / fname).write_bytes(b"video")
    url = "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p2196695849.webp"
    http = fake_http(
        abstracts={"1432146": {"title": "钢铁侠 Iron Man (2008)", "release_year": "2008"}},
        searches={"Iron Man 2008": [{"id": "1432146", "title": "钢铁侠", "year": "2008"}]},
        details={"1432146": {"id": "1432146", "cover": "https://movie.douban.com/photos/photo/2196695849/"}},
    )
    douban = DoubanService(cfg, store, http)
    lf = LocalFile(path=fname)
    report = SyncReport()
    douban.match_local(lf, report)
    assert lf.subject_id == "1432146"
    assert store.get_movie("1432146").cover_url == url


def test_douban_http_poster_bytes_rejects_html(cfg, monkeypatch):
    """DoubanHTTP 层也要拦截伪装成图片的 HTML 响应。"""
    from app.http_client import DoubanHTTP
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    monkeypatch.setattr(http, "request_bytes", lambda *a, **k: b"<!DOCTYPE html><html>" + b"x" * 1000)
    assert http.poster_bytes("https://img3.doubanio.com/x.webp") is None
    monkeypatch.setattr(http, "request_bytes", lambda *a, **k: FAKE_POSTER)
    assert http.poster_bytes("https://img3.doubanio.com/x.webp") == FAKE_POSTER


def test_sync_modes_only_run_requested_stages(cfg, store, fake_http, tmp_path):
    (tmp_path / "Only.Local.2020.mp4").write_bytes(b"x")
    logs = []
    engine, renderer = _engine(cfg, store, fake_http, logs)

    r = engine.run(mode="posters")
    assert r.ok and not r.report.local_added
    assert renderer.rendered == 1

    r = engine.run(mode="local")
    assert r.ok and len(r.report.local_added) == 1

    r = engine.run(mode="online")
    assert r.ok and not r.report.local_added

    r = engine.run(mode="bogus")
    assert not r.ok and "未知同步模式" in r.report.errors[0]


def test_local_sync_fetches_local_posters_and_logs_stages(cfg, store, fake_http, tmp_path, capsys):
    """「仅同步本地」的新片也要立即抓海报，并记录各阶段耗时。"""
    fname = "Rose.2026.1080p.BluRay.mp4"
    (tmp_path / fname).write_bytes(b"video")
    cfg.section("douban")["id_overrides"] = {"Rose.2026": "35322132"}
    url = "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p2935294362.jpg"
    http = fake_http(
        abstracts={"35322132": {"title": "罗斯 Rose (2026)", "release_year": "2026"}},
        details={"35322132": {"id": "35322132", "pic": url}},
        poster=FAKE_POSTER,
    )
    store.upsert_movie(Movie(subject_id="99999999", title="仅已看", cover_url=""))
    logs = []
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http),
                        DummyRenderer(), log=logs.append)
    outcome = engine.run(mode="local")

    assert outcome.ok
    assert outcome.report.posters_downloaded == 1
    assert store.get_movie("35322132").cover_url == url.replace(".jpg", ".webp")
    poster = cfg.section("storage")["poster_dir"] + "/35322132.webp"
    with open(poster, "rb") as f:
        assert f.read() == FAKE_POSTER
    # local_only 不应为历史无海报的非本地影片触发详情请求
    assert ("detail", "99999999") not in http.calls
    assert "阶段完成: 海报补齐" in "\n".join(logs)
    assert "海报落盘: 35322132" in capsys.readouterr().out
    assert "海报补齐" in outcome.report.stages


def test_poster_download_failure_is_reported(cfg, store, fake_http):
    """海报下载失败要写进 report.errors / poster_errors，不再静默吞掉。"""
    url = "https://img3.doubanio.com/view/photo/s_ratio_poster/public/p1.webp"
    store.upsert_movie(Movie(subject_id="42", title="无图", cover_url=url))
    http = fake_http(poster=b"<!DOCTYPE html><html>rate limited</html>")
    report = SyncReport()
    DoubanService(cfg, store, http).sync_posters(report)
    assert report.posters_downloaded == 0
    assert any("42" in e and "海报下载失败" in e for e in report.poster_errors)
    assert any("42" in e for e in report.errors)


def test_detail_failure_short_circuits_retries(cfg, store, fake_http):
    """同一影片详情持续失败时，短期负缓存避免每次同步重复退避。"""
    store.upsert_movie(Movie(subject_id="1302047", title="切肤之爱", cover_url=""))
    http = fake_http(details={})
    svc = DoubanService(cfg, store, http)
    r1, r2 = SyncReport(), SyncReport()
    svc.sync_posters(r1)
    svc.sync_posters(r2)
    assert http.calls.count(("detail", "1302047")) == 1
    assert r2.poster_errors


def test_reconcile_removes_stale_movie_and_orphan_on_sync(cfg, store, fake_http, tmp_path):
    """纠正错配后，旧的错误影片条目不得残留于数据库或页面。"""
    from app.models import LocalFile
    fname = "平安夜.Silent.Night.2002.1080p.WEBRip.x264-RARBG.mp4"
    (tmp_path / fname).write_bytes(b"video")
    cfg.section("douban")["id_overrides"] = {"平安夜.Silent.Night.2002": "1407149"}
    store.upsert_movie(Movie(subject_id="34951617", title="平安夜", year=2021))
    store.upsert_local_file(LocalFile(path=fname, subject_id="34951617"))
    http = fake_http(abstracts={"1407149": {"title": "寂静的夜 Silent Night (2002)", "release_year": "2002"}})
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http), DummyRenderer())

    outcome = engine.run(mode="local")
    assert outcome.ok
    assert store.get_movie("34951617") is None
    assert store.get_movie("1407149") is not None
    assert outcome.report.orphans_removed == ["34951617"]
    assert all(r["subject_id"] != "34951617" for r in store.build_movies_view())


def test_manual_entry_binds_offline_movie(cfg, store, fake_http, tmp_path):
    """豆瓣未收录影片通过 manual_entries 离线绑定，绝不触发搜索/详情请求。"""
    from app.models import LocalFile
    fname = "大同.Datong.2015.1080p.WEBRip.mp4"
    (tmp_path / fname).write_bytes(b"video")
    cfg.section("douban")["manual_entries"] = {
        "大同.Datong.2015": {
            "subject_id": "manual_datong_2015",
            "title": "大同", "original_title": "The Chinese Mayor", "year": 2015,
            "genres": ["纪录片"], "countries": ["中国大陆"], "directors": ["周浩"],
            "duration": "86分钟", "url": "https://www.imdb.com/title/tt4056808/",
        }
    }
    http = fake_http()
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http), DummyRenderer())
    outcome = engine.run(mode="local")
    assert outcome.ok
    assert store.all_local_files()[0].subject_id == "manual_datong_2015"
    mov = store.get_movie("manual_datong_2015")
    assert mov.title == "大同" and mov.year == 2015 and mov.source == "manual"
    assert mov.countries == ["中国大陆"] and mov.directors == ["周浩"]
    assert http.calls == []  # 全程零网络


def test_manual_entry_reconciles_existing_wrong_match(cfg, store, fake_http):
    """在 manual_entries 新增条目后，已有的错配本地文件自动纠正。"""
    from app.models import LocalFile
    fname = "大同.Datong.2015.1080p.mp4"
    cfg.section("douban")["manual_entries"] = {
        "大同.Datong.2015": {"subject_id": "manual_datong_2015", "title": "大同", "year": 2015}
    }
    store.upsert_movie(Movie(subject_id="10759922", title="天下大同", year=2012))
    store.upsert_local_file(LocalFile(path=fname, subject_id="10759922"))
    douban = DoubanService(cfg, store, fake_http())
    rep = SyncReport()
    douban.reconcile_overrides(rep)
    assert store.all_local_files()[0].subject_id == "manual_datong_2015"
    assert rep.local_rematched


def test_manual_poster_override_local_file(cfg, store, fake_http, tmp_path):
    """本地手动海报直接落盘，且不再请求豆瓣详情。"""
    from pathlib import Path
    src = tmp_path / "1302047.jpg"
    src.write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 1000)
    cfg.section("douban")["poster_overrides"] = {"1302047": str(src)}
    store.upsert_movie(Movie(subject_id="1302047", title="切肤之爱", cover_url=""))
    http = fake_http(details={})
    rep = SyncReport()
    DoubanService(cfg, store, http).sync_posters(rep)
    poster = Path(cfg.section("storage")["poster_dir"]) / "1302047.webp"
    assert poster.read_bytes() == src.read_bytes()
    assert rep.posters_downloaded == 1
    assert ("detail", "1302047") not in http.calls


def test_manual_poster_override_http_keeps_external_url(cfg, store, fake_http):
    """外链海报覆盖豆瓣地址，且不把 .jpg/.png 改写成 .webp。"""
    url = "https://image.tmdb.org/t/p/w500/zwGaUMm0wAqi0wkO7LJDlwoA5LP.jpg"
    cfg.section("douban")["poster_overrides"] = {"1302047": url}
    store.upsert_movie(Movie(subject_id="1302047", title="切肤之爱", cover_url=""))
    http = fake_http(details={})
    rep = SyncReport()
    DoubanService(cfg, store, http).sync_posters(rep)
    assert rep.posters_downloaded == 1
    assert store.get_movie("1302047").cover_url == url
    assert ("poster", url) in http.calls
    assert ("detail", "1302047") not in http.calls


def test_tmdb_fallback_when_douban_detail_denied(cfg, store, fake_http, monkeypatch):
    """豆瓣详情 403 时，配置 TMDB Key 后自动按片名+年份兜底取海报。"""
    from app.http_client import DoubanHTTP
    url = "https://image.tmdb.org/t/p/w500/9IjvznJhjlGu1fmKZ546nEf3hu7.jpg"
    cfg.section("network")["tmdb_api_key"] = "test-key"
    store.upsert_movie(Movie(subject_id="3240436", title="自杀俱乐部", year=2002, cover_url=""))
    http = fake_http(details={}, poster=FAKE_POSTER)
    monkeypatch.setattr(http, "tmdb_search_poster",
                        lambda title, year, key, size: url if year == 2002 else "")
    svc = DoubanService(cfg, store, http)
    rep = SyncReport()
    svc.sync_posters(rep)
    assert rep.posters_resolved == 1 and rep.posters_downloaded == 1
    assert ("poster", url) in http.calls
    assert svc.tmdb_api_key == "test-key"


def test_sync_release_dates_stage_fixes_rerelease(cfg, store, fake_http):
    """同步流程包含上映日期校正阶段：重映日期被替换为最早公映日。"""
    cfg.section("douban")["enabled"] = True
    store.set_states({"time_precision_version": "2", "meta_version": "4"})
    store.upsert_movie(Movie(subject_id="2131459", title="机器人总动员", year=2008,
                             pubdate="2026-08-19", release_date="2026-08-19",
                             meta_checked=True))
    store.upsert_local_file(LocalFile(path="wall-e.mkv", subject_id="2131459"))

    class Lookup:
        def lookup(self, sids):
            return {"2131459": "2008-06-27"} if "2131459" in sids else {}

    http = fake_http(interests={0: {"total": 0, "interests": []}},
                     wish_interests={0: {"total": 0, "interests": []}})
    douban = DoubanService(cfg, store, http, release_lookup=Lookup())
    engine = SyncEngine(cfg, store, http, douban, DummyRenderer())
    outcome = engine.run(mode="online")
    assert outcome.ok
    assert outcome.report.release_dates_checked == 1
    assert outcome.report.release_dates_fixed == 1
    assert store.get_movie("2131459").release_date == "2008-06-27"
