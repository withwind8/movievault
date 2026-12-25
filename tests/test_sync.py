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
