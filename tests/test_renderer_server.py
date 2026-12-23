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
from app.renderer import Renderer
from app.server import WebServer
from app.sync import SyncEngine


@pytest.fixture
def template(tmp_path, monkeypatch):
    tpl = tmp_path / "index.html"
    tpl.write_text(
        "<title>__PAGE_TITLE__</title><h1>__PAGE_SUBTITLE__</h1>"
        "<script>const MOVIES = __MOVIES_JSON__;</script>", encoding="utf-8",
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


def test_render_uses_local_poster_only(cfg, store, template):
    store.upsert_movie(Movie(subject_id="9", title="远程海报", cover_url="https://img.doubanio.com/x.jpg"))
    store.upsert_local_file(LocalFile(path="x.mp4", subject_id="9"))
    r = make_renderer(cfg, store, template)
    data = json.loads(r.data_json())
    assert data[0]["cover"] == ""  # 未下载 -> 不用远程地址（防盗链）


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
