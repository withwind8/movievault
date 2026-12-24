"""同步引擎摘要日志测试（网络全部 mock）。"""
from __future__ import annotations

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
                     poster=b"x" * 1000)
    store.upsert_movie(Movie(subject_id="1302047", title="切肤之爱", cover_url=""))
    douban = DoubanService(cfg, store, http)
    report = SyncReport()
    douban.sync_posters(report)

    assert report.posters_resolved == 1
    assert report.posters_downloaded == 1
    assert store.get_movie("1302047").cover_url == url
    poster = cfg.section("storage")["poster_dir"] + "/1302047.webp"
    with open(poster, "rb") as f:
        assert f.read() == b"x" * 1000
    assert any(call[0] == "poster" and "s_ratio_poster" in call[1] and call[1].endswith(".webp")
               for call in http.calls)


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
