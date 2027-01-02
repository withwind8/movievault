"""渲染器与 Web 服务测试。"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.models import LocalFile, Movie, WatchedRecord
from app.renderer import LazyRenderer, Renderer
from app.server import WebServer
from app.sync import SyncEngine


@pytest.fixture
def template(tmp_path, monkeypatch):
    tpl = tmp_path / "index.html"
    tpl.write_text(
        "<title>__PAGE_TITLE__</title><h1>__PAGE_SUBTITLE__</h1>"
        "<script>const AUTH_ENABLED = __AUTH_ENABLED__;\nconst MOVIES = __MOVIES_JSON__;\n"
        "const APP_VERSION = __APP_VERSION__;\nlet dataVersion = __DATA_VERSION__;</script>",
        encoding="utf-8",
    )
    monkeypatch.setenv("MOVIEVAULT_TEMPLATE", str(tpl))
    return tpl


def make_renderer(cfg, store, template):
    cfg.section("server")["output_dir"] = str(Path(cfg.section("storage")["data_dir"]))
    return Renderer(cfg, store, {"1": "/posters/1.webp"})


def test_render_injects_data_and_text(cfg, store, template):
    store.upsert_movie(Movie(subject_id="1", title="测试电影", year=2020, rating=8.5, genres=["剧情"]))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1"))
    r = make_renderer(cfg, store, template)
    out = r.render()
    html = out.read_text(encoding="utf-8")
    assert "测试片库" in html
    assert "MY_MOVIES" not in html
    data = json.loads(html.split("const MOVIES = ", 1)[1].split(";", 1)[0])
    assert data[0]["title"] == "测试电影"
    assert data[0]["cover"] == "/posters/1.webp"
    assert data[0]["local"] is True
    assert 'const APP_VERSION = ' in html and 'let dataVersion = ' in html
    assert '__APP_VERSION__' not in html and '__DATA_VERSION__' not in html


def test_render_uses_local_poster_only(cfg, store, template):
    store.upsert_movie(Movie(subject_id="9", title="远程海报", cover_url="https://img.doubanio.com/x.jpg"))
    store.upsert_local_file(LocalFile(path="x.mp4", subject_id="9"))
    r = make_renderer(cfg, store, template)
    data = json.loads(r.data_json())
    assert data[0].get("cover", "") == ""  # 未下载 -> 不用远程地址（防盗链）
    # 精简数据：不下发无用大字段，也不下发默认空值
    assert "files" not in data[0] and "url" not in data[0]


def test_render_includes_summary_for_search(cfg, store, template):
    store.upsert_movie(Movie(subject_id="51", title="概要影片", summary="一个关于记忆与时间的故事"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="51"))
    r = make_renderer(cfg, store, template)
    data = json.loads(r.data_json())
    assert data[0]["summary"] == "一个关于记忆与时间的故事"


def test_cover_appears_immediately_after_poster_lands(cfg, store, template):
    """海报在 Renderer 初始化之后落盘时，无需重启即可在数据中看到带版本的 cover。"""
    import os
    store.upsert_movie(Movie(subject_id="99", title="新片"))
    store.upsert_local_file(LocalFile(path="新片.mp4", subject_id="99"))
    r = Renderer(cfg, store, {})
    assert r.movies()[0].get("cover", "") == ""
    poster = Path(cfg.section("storage")["poster_dir"]) / "99.webp"
    poster.parent.mkdir(parents=True, exist_ok=True)
    poster.write_bytes(b"RIFF" + b"\x00" * 40 + b"WEBP")
    cover = r.movies()[0]["cover"]
    assert cover.startswith("/posters/99.webp?v=")
    # 海报被重下（mtime 变化）后 URL 版本随之变化，浏览器缓存即时失效
    os.utime(poster, (poster.stat().st_atime, poster.stat().st_mtime + 2))
    assert r.movies()[0]["cover"] != cover


def test_render_marks_playable_subtitles_and_auth_flag(cfg, store, tmp_path, template):
    (tmp_path / "film.mp4").write_bytes(b"video")
    (tmp_path / "film.zh.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    store.upsert_movie(Movie(subject_id="7", title="可播放影片"))
    store.upsert_local_file(LocalFile(path="film.mp4", subject_id="7"))
    cfg.section("auth")["password"] = "pw"
    r = make_renderer(cfg, store, template)
    html = r.render().read_text(encoding="utf-8")
    assert "const AUTH_ENABLED = 1;" in html
    data = json.loads(r.data_json())
    assert data[0]["playable"] is True
    assert data[0]["subtitles"] == [{"index": 0, "label": "中文", "lang": "zh"}]
    # 不应把服务器路径写进前端数据
    assert str(tmp_path) not in json.dumps(data, ensure_ascii=False)


def test_render_wish_fields_and_sort_button(cfg, store, template):
    from app.models import WishRecord
    store.upsert_movie(Movie(subject_id="21", title="想看电影", year=2024, rating=7.8))
    store.upsert_wish(WishRecord(subject_id="21", title="想看电影", wish_date="2024-03-05"))
    r = make_renderer(cfg, store, template)
    data = json.loads(r.data_json())
    assert data[0]["wish"] is True
    assert data[0]["wish_date"] == "2024-03-05"
    html = (Path(__file__).resolve().parent.parent / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'data-sort="wish"' in html
    assert html.index('data-sort="watched"') < html.index('data-sort="wish"') < html.index('data-sort="mtime"')


def test_render_media_type_field_and_filter(cfg, store, template):
    store.upsert_movie(Movie(subject_id="31", title="某剧", media_type="tv"))
    store.upsert_movie(Movie(subject_id="32", title="某电影", media_type="movie"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="31"))
    store.upsert_local_file(LocalFile(path="b.mp4", subject_id="32"))
    r = make_renderer(cfg, store, template)
    rows = {m["subject_id"]: m for m in json.loads(r.data_json())}
    assert rows["31"]["media_type"] == "tv" and rows["32"]["media_type"] == "movie"
    html = (Path(__file__).resolve().parent.parent / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'key:\'type\'' in html and "media_type==='tv'" in html


def test_render_release_date_field(cfg, store, template):
    store.upsert_movie(Movie(subject_id="41", title="有日期", year=1999, release_date="1999-10-01"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="41"))
    r = make_renderer(cfg, store, template)
    data = json.loads(r.data_json())
    assert data[0]["release_date"] == "1999-10-01"


def test_render_non_playable_when_only_watched(cfg, store, template):
    store.upsert_movie(Movie(subject_id="8", title="仅记录影片"))
    store.upsert_watched(WatchedRecord(subject_id="8", title="仅记录影片", my_rating=4))
    r = make_renderer(cfg, store, template)
    data = json.loads(r.data_json())
    assert data[0].get("playable", False) is False
    assert data[0].get("subtitles", []) == []
    # 未启用密码时 AUTH_ENABLED 为 0
    html = r.render().read_text(encoding="utf-8")
    assert "const AUTH_ENABLED = 0;" in html


def test_server_endpoints(cfg, store, template):
    from app.douban_service import DoubanService
    from app.http_client import DoubanHTTP
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    douban = DoubanService(cfg, store, http)
    engine = SyncEngine(cfg, store, http, douban, make_renderer(cfg, store, template))
    make_renderer(cfg, store, template).render()
    server = WebServer(cfg, engine, make_renderer(cfg, store, template))
    server.port = 0  # 让 OS 分配端口
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for _ in range(100):
        if server._httpd is not None:
            break
        time.sleep(0.02)
    port = server._httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"

    try:
        assert urllib.request.urlopen(base + "/api/health").status == 200
        status = json.loads(urllib.request.urlopen(base + "/api/status").read())
        assert "counts" in status and status["running"] is False
        html = urllib.request.urlopen(base + "/").read().decode()
        assert "测试片库" in html
        movies = json.loads(urllib.request.urlopen(base + "/api/movies").read())
        assert isinstance(movies, list)
        # 鉴权：POST sync 无 token -> 401
        req = urllib.request.Request(base + "/api/sync", data=b"{}", method="POST")
        try:
            urllib.request.urlopen(req)
            assert False, "应返回 401"
        except urllib.error.HTTPError as e:
            assert e.code == 401
    finally:
        server.shutdown()


def test_client_disconnect_does_not_emit_500(cfg, store, template):
    """浏览器提前取消加载导致的 BrokenPipeError 应静默忽略，不补发 500。"""
    from app.douban_service import DoubanService
    from app.http_client import DoubanHTTP
    from app.server import ClientDisconnected

    http = DoubanHTTP(cfg, sleep=lambda _: None)
    douban = DoubanService(cfg, store, http)
    renderer = make_renderer(cfg, store, template)
    renderer.render()
    server = WebServer(cfg, SyncEngine(cfg, store, http, douban, renderer), renderer)

    class BrokenFile:
        def write(self, _):
            raise BrokenPipeError(32, "Broken pipe")

    class FakeHandler:
        path = "/"
        headers = {}

        def __init__(self):
            self.wfile = BrokenFile()
            self.sent = []

        def send_response(self, code):
            self.sent.append(code)

        def send_header(self, *args):
            pass

        def end_headers(self):
            pass

    h = FakeHandler()
    server.handle_get(h)
    assert h.sent == [200]  # 没有尝试发送 500
    with pytest.raises(ClientDisconnected):
        server._send(h, 200, b"x")


def test_concurrent_shutdown_is_safe(cfg, store, template):
    """服务线程自然退出与外部 shutdown() 并发时不应出现 None 属性竞态。"""
    from app.douban_service import DoubanService
    from app.http_client import DoubanHTTP
    from app.sync import SyncEngine

    http = DoubanHTTP(cfg, sleep=lambda _: None)
    renderer = make_renderer(cfg, store, template)
    renderer.render()
    server = WebServer(cfg, SyncEngine(cfg, store, http, DoubanService(cfg, store, http), renderer), renderer)
    server.port = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for _ in range(100):
        if server._httpd is not None:
            break
        time.sleep(0.02)
    errors = []

    def call_shutdown():
        try:
            server.shutdown()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=call_shutdown)
    t2 = threading.Thread(target=call_shutdown)
    t1.start(); t2.start()
    t1.join(timeout=5); t2.join(timeout=5)
    thread.join(timeout=5)
    assert not errors
    assert server._httpd is None


def test_atomic_render_and_lazy_renderer(cfg, store, template):
    """渲染原子替换不留临时文件；LazyRenderer 可刷新海报路径。"""
    cfg.section("server")["output_dir"] = str(Path(cfg.section("storage")["data_dir"]))
    lazy = LazyRenderer(cfg, store, {})
    out = lazy.render()
    assert "<title>测试片库</title>" in out.read_text(encoding="utf-8")
    assert not out.with_name("index.html.tmp").exists()
    lazy.refresh({"1": "/posters/1.webp"})
    store.upsert_movie(Movie(subject_id="1", title="新片"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1"))
    assert json.loads(lazy.data_json())[0]["cover"] == "/posters/1.webp"


def test_data_version_and_public_icons(cfg, store, template):
    """轻量数据版本与 /api/movies ETag 一致，图标与 manifest 免登录可访问。"""
    from app.douban_service import DoubanService
    from app.http_client import DoubanHTTP
    from app import __version__

    store.upsert_movie(Movie(subject_id="1", title="测试电影"))
    store.upsert_local_file(LocalFile(path="a.mp4", subject_id="1"))
    renderer = make_renderer(cfg, store, template)
    html = renderer.render().read_text(encoding="utf-8")
    assert json.loads(html.split("const APP_VERSION = ", 1)[1].split(";", 1)[0]) == __version__
    injected_version = json.loads(html.split("let dataVersion = ", 1)[1].split(";", 1)[0])

    http = DoubanHTTP(cfg, sleep=lambda _: None)
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http), renderer)
    cfg.section("auth")["password"] = "pw"
    server = WebServer(cfg, engine, renderer)
    server.port = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for _ in range(100):
        if server._httpd is not None:
            break
        time.sleep(0.02)
    port = server._httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # 图标与 manifest 无需登录，保证登录页与主页面图标一致
        for path, expect in (("/icon.svg", b"<svg"), ("/favicon.ico", b"\x00\x00"),
                             ("/apple-touch-icon.png", b"\x89PNG"), ("/icon-192.png", b"\x89PNG"),
                             ("/icon-512.png", b"\x89PNG")):
            resp = urllib.request.urlopen(base + path)
            assert resp.status == 200
            assert resp.read().startswith(expect)
        manifest = json.loads(urllib.request.urlopen(base + "/manifest.webmanifest").read())
        assert manifest["display"] == "standalone"
        assert manifest["icons"][0]["src"] == "/icon-192.png"
        assert manifest["short_name"] == "测试片库"
        # 未登录访问数据接口应 401
        try:
            urllib.request.urlopen(base + "/api/data-version")
            assert False, "应返回 401"
        except urllib.error.HTTPError as e:
            assert e.code == 401

        # 登录并校验版本摘要与 ETag 一致
        req = urllib.request.Request(base + "/api/login", data=b'{"password":"pw"}',
                                     headers={"Content-Type": "application/json"}, method="POST")
        cookie = urllib.request.urlopen(req).headers.get("Set-Cookie", "").split(";", 1)[0]
        hdrs = {"Cookie": cookie}
        vresp = urllib.request.urlopen(urllib.request.Request(base + "/api/data-version", headers=hdrs))
        ver = json.loads(vresp.read())
        assert ver["etag"] == injected_version and ver["count"] == 1
        assert vresp.headers.get("Cache-Control") == "no-store"
        mresp = urllib.request.urlopen(urllib.request.Request(base + "/api/movies", headers=hdrs))
        assert mresp.headers.get("ETag") == ver["etag"]
        assert json.loads(mresp.read())[0]["title"] == "测试电影"

        # 数据变化后版本摘要随之变化（render 刷新缓存）
        store.upsert_movie(Movie(subject_id="2", title="新增电影"))
        store.upsert_local_file(LocalFile(path="b.mp4", subject_id="2"))
        renderer.render()
        changed = json.loads(urllib.request.urlopen(
            urllib.request.Request(base + "/api/data-version", headers=hdrs)).read())
        assert changed["etag"] != ver["etag"] and changed["count"] == 2
    finally:
        server.shutdown()


def test_ios_webapp_safe_area_and_whole_page_pull():
    """iOS 主屏 Web App：状态栏融合、安全区避让、整页跟随下拉。"""
    tpl_path = Path(__file__).resolve().parent.parent / "app" / "templates" / "index.html"
    html = tpl_path.read_text(encoding="utf-8")
    assert 'viewport-fit=cover' in html
    assert 'apple-mobile-web-app-status-bar-style" content="black-translucent"' in html
    assert 'theme-color" content="#0e1014"' in html
    for var in ("safe-area-inset-top", "safe-area-inset-bottom",
                "safe-area-inset-left", "safe-area-inset-right"):
        assert var in html
    # 顶部元素显示时避开刘海；工具栏展开时下移避开系统状态栏，收起时连偏移一起移出
    assert "header{padding:calc(44px + var(--sat))" in html
    assert "position:sticky;top:calc(var(--sat) + var(--tb-offset))" in html
    assert "--tb-offset:max(12px, calc(52px - var(--sat)))" in html
    assert ".toolbar.toolbar-hidden{transform:translateY(calc(-100% - var(--sat) - var(--tb-offset)))}" in html
    # 下拉刷新整页跟随：内容层整体位移而非仅出现独立提示条
    assert "body.ptr-pulling > .wrap," in html and "var(--ptr-y,0px)" in html
    assert "body.ptr-pulling > .toolbar{transition:none !important}" in html
    assert "body.style.setProperty('--ptr-y', v)" in html
    # 切换排序后回到首张卡片（紧贴吸顶工具栏下沿）
    assert "toolbar.classList.remove('toolbar-hidden')" in html
    assert "grid.getBoundingClientRect().top <= 0" in html
    assert html.index('data-sort="mine"') > html.index('data-sort="rating"')
    assert html.index('data-sort="mine"') < html.index('data-sort="year"')
    assert "parseFloat(getComputedStyle(toolbar).top)" in html
    assert "window.scrollTo({ top: Math.max(0, window.scrollY + gridRect.top - headerOffset), behavior: 'smooth' })" in html
    # 主流移动端体验加固
    assert "overscroll-behavior-y:contain" in html
    assert "touch-action:manipulation" in html
    assert "-webkit-tap-highlight-color:transparent" in html
    assert "min-height:100dvh" in html
    login = (tpl_path.parent / "login.html").read_text(encoding="utf-8")
    assert "viewport-fit=cover" in login and "safe-area-inset-top" in login



def test_mobile_sort_row_does_not_wrap_label_or_widen_page():
    """移动端排序行：标签不竖排、按钮不压缩，滚动容器不超出页面宽度。"""
    html = (Path(__file__).resolve().parent.parent / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    assert ".sort-label{font-size:12px;color:var(--muted);margin-right:4px;flex:none;white-space:nowrap}" in html
    assert "font-size:13px;cursor:pointer;transition:.2s;white-space:nowrap;flex:none;" in html
    assert "flex-wrap:nowrap;padding-bottom:2px;scrollbar-width:none;min-width:0;max-width:100%;-webkit-overflow-scrolling:touch" in html


def _fake_request(peer, headers=None):
    from email.message import Message
    from types import SimpleNamespace
    hdrs = Message()
    for key, value in (headers or []):
        hdrs[key] = value
    return SimpleNamespace(client_address=(peer, 12345), headers=hdrs)


def test_client_ip_resolves_real_address_behind_docker_and_proxy():
    """Docker 网关/本机反代来源采信转发头；公网直连伪造转发头无效。"""
    from app.server import WebServer
    resolve = WebServer._client_ip

    # 1) 反代经 Docker 网关连入：多级代理从右向左取第一个公网地址
    h = _fake_request("172.18.0.1", [("X-Forwarded-For", "8.8.8.8, 10.0.0.5, 172.18.0.1")])
    assert resolve(object(), h) == "8.8.8.8"
    # 2) 群晖反代同时下发 X-Real-IP 与 X-Forwarded-For 时优先 XFF
    h = _fake_request("172.18.0.1", [("X-Forwarded-For", "1.1.1.1"),
                                     ("X-Real-IP", "1.1.1.1")])
    assert resolve(object(), h) == "1.1.1.1"
    # 3) 仅 X-Real-IP（无 XFF）时使用 X-Real-IP
    h = _fake_request("127.0.0.1", [("X-Real-IP", "8.8.4.4")])
    assert resolve(object(), h) == "8.8.4.4"
    # 4) 局域网客户端经本机反代：XFF 全为内网时取最左端真实客户端
    h = _fake_request("172.18.0.1", [("X-Forwarded-For", "192.168.1.24, 127.0.0.1")])
    assert resolve(object(), h) == "192.168.1.24"
    # 5) 公网直连：忽略伪造的转发头，记录真实对端
    h = _fake_request("1.1.1.1", [("X-Forwarded-For", "8.8.8.8"), ("X-Real-IP", "8.8.8.8")])
    assert resolve(object(), h) == "1.1.1.1"
    # 6) host 网络模式直连局域网客户端：无转发头直接取对端
    h = _fake_request("192.168.1.24")
    assert resolve(object(), h) == "192.168.1.24"
    # 7) IPv6（含方括号/端口）与多行 XFF 头
    h = _fake_request("127.0.0.1", [("X-Forwarded-For", "[2001:4860:4860::8888]:443"),
                                     ("X-Forwarded-For", "172.18.0.1")])
    assert resolve(object(), h) == "2001:4860:4860::8888"
    # 8) 非法头忽略，回退对端
    h = _fake_request("172.18.0.1", [("X-Forwarded-For", "not-an-ip"), ("X-Real-IP", "???")])
    assert resolve(object(), h) == "172.18.0.1"
