"""播放器与访问鉴权的 HTTP 端到端测试（真实标准库服务 + 真实模板）。"""
from __future__ import annotations

import gzip
import http.client
import json
import threading
import time
from pathlib import Path

import pytest

from conftest import FAKE_POSTER

from app.douban_service import DoubanService
from app.http_client import DoubanHTTP
from app.models import LocalFile, Movie
from app.renderer import Renderer
from app.server import WebServer
from app.sync import SyncEngine

PROJECT = Path(__file__).resolve().parent.parent
REAL_TEMPLATE = PROJECT / "app" / "templates" / "index.html"
REAL_LOGIN = PROJECT / "app" / "templates" / "login.html"


class Client:
    def __init__(self, port: int):
        self.port = port

    def req(self, method: str, path: str, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            raw = resp.getheaders()
            status = resp.status
        finally:
            conn.close()
        lower = {}
        cookies = []
        for k, v in raw:
            kl = k.lower()
            if kl == "set-cookie":
                cookies.append(v)
            lower[kl] = v
        return status, lower, cookies, data

    def login(self, password: str = "pw"):
        status, headers, cookies, _ = self.req(
            "POST", "/api/login", {"Content-Type": "application/json"},
            json.dumps({"password": password}),
        )
        cookie = cookies[0].split(";", 1)[0] if cookies else ""
        return status, headers, cookie


@pytest.fixture
def player_server(cfg, store, tmp_path, monkeypatch):
    """启动带登录密码、真实模板、含一个视频与中英文字幕的服务。"""
    monkeypatch.setenv("MOVIEVAULT_TEMPLATE", str(REAL_TEMPLATE))
    monkeypatch.setenv("MOVIEVAULT_LOGIN_TEMPLATE", str(REAL_LOGIN))
    cfg.section("auth").update({
        "password": "pw", "session_days": 1, "cookie_secure": False,
        "max_failed_attempts": 2, "lockout_seconds": 60,
    })
    cfg.section("library")["paths"] = [str(tmp_path)]
    (tmp_path / "movie.mp4").write_bytes(b"0123456789" * 200)
    (tmp_path / "movie.zh.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,500\n你好，世界\n", encoding="utf-8")
    (tmp_path / "movie.en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:03,500\nHello world\n", encoding="utf-8")
    posters = Path(cfg.section("storage")["poster_dir"])
    posters.mkdir(parents=True, exist_ok=True)
    (posters / "42.webp").write_bytes(FAKE_POSTER)
    (posters / "43.webp").write_bytes(b"<!DOCTYPE html><html>" + b"x" * 1000)
    store.upsert_movie(Movie(subject_id="42", title="测试影片", year=2020, rating=8.1))
    store.upsert_local_file(LocalFile(path="movie.mp4", subject_id="42"))
    cfg.section("server")["output_dir"] = str(Path(cfg.section("storage")["data_dir"]))

    http = DoubanHTTP(cfg, sleep=lambda _: None)
    douban = DoubanService(cfg, store, http)
    renderer = Renderer(cfg, store, {"42": "/posters/42.webp"})
    renderer.render()
    engine = SyncEngine(cfg, store, http, douban, renderer)
    server = WebServer(cfg, engine, renderer)
    server.port = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for _ in range(150):
        if server._httpd is not None:
            break
        time.sleep(0.02)
    port = server._httpd.server_address[1]
    yield Client(port), server, cfg, store
    server.shutdown()
    thread.join(timeout=5)


# ------------------------------ 登录与鉴权 ---------------------------------
def test_endpoints_require_login_then_succeed(player_server):
    c, _, _, _ = player_server
    # 公开端点
    status, _, _, body = c.req("GET", "/api/health")
    assert status == 200 and json.loads(body)["ok"] is True
    status, headers, _, body = c.req("GET", "/login")
    assert status == 200 and "测试片库" in body.decode() and b'id="password"' in body
    assert headers.get("cache-control") == "no-store"

    # 未登录：页面跳登录，其余 401
    status, headers, _, _ = c.req("GET", "/")
    assert status == 302 and headers["location"] == "/login?next=/"
    for path in ("/api/movies", "/api/status", "/posters/42.webp", "/media/42",
                 "/subtitles/42/0.vtt", "/static/movi-player/0.4.1/movi.wasm"):
        status, _, _, body = c.req("GET", path)
        assert status == 401, path
        assert json.loads(body)["error"] == "login_required"
    # 安全响应头
    _, headers, _, _ = c.req("GET", "/api/health")
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    csp = headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "'wasm-unsafe-eval'" in csp and "worker-src 'self' blob:" in csp

    # 错误密码
    status, _, cookie = c.login("wrong")
    assert status == 401 and cookie == ""

    # 正确密码
    status, headers, cookie = c.login("pw")
    assert status == 200 and cookie.startswith("mv_session=")
    set_cookie = headers["set-cookie"]
    assert "HttpOnly" in set_cookie and "SameSite=Lax" in set_cookie
    assert "Max-Age=86400" in set_cookie and "Path=/" in set_cookie
    assert "Secure" not in set_cookie

    auth = {"Cookie": cookie}
    # 页面与 API
    status, headers, _, body = c.req("GET", "/", auth)
    html = body.decode()
    assert status == 200 and "测试片库" in html
    assert "const AUTH_ENABLED = 1;" in html
    assert 'id="playerModal"' in html and "data-play" in html and 'id="logoutBtn"' in html
    assert headers["x-frame-options"] == "DENY"

    status, _, _, body = c.req("GET", "/api/movies", auth)
    movies = json.loads(body)
    m = next(x for x in movies if x["subject_id"] == "42")
    assert m["playable"] is True
    assert m["file_size"] == 2000  # 精确大小供内置解码器跳过 HEAD 探测
    assert [s["label"] for s in m["subtitles"]] == ["中文", "English"]
    assert all("path" not in s for s in m["subtitles"])  # 不泄露服务器路径

    status, _, _, body = c.req("GET", "/api/status", auth)
    assert status == 200 and "counts" in json.loads(body)

    status, headers, _, body = c.req("GET", "/posters/42.webp", auth)
    assert status == 200 and body == FAKE_POSTER and headers["content-type"] == "image/webp"
    assert headers["cache-control"] == "private, no-cache" and headers.get("etag")
    status, _, _, body = c.req("GET", "/posters/42.webp", {**auth, "If-None-Match": headers["etag"]})
    assert status == 304 and body == b""
    # 历史误存的 HTML 海报不得作为图片返回
    status, _, _, _ = c.req("GET", "/posters/43.webp", auth)
    assert status == 404

    # 已登录访问登录页 -> 跳首页
    status, headers, _, _ = c.req("GET", "/login", auth)
    assert status == 302 and headers["location"] == "/"

    # 退出：清除 Cookie
    status, headers, cookies, _ = c.req("POST", "/api/logout", auth, b"{}")
    assert status == 200
    assert "Max-Age=0" in headers["set-cookie"]


def test_login_lockout_after_failed_attempts(player_server):
    c, _, _, _ = player_server  # max_failed_attempts=2
    assert c.login("bad")[0] == 401
    assert c.login("bad")[0] == 401  # 触发锁定
    status, headers, cookie = c.login("pw")  # 锁定期间正确密码也被拒
    assert status == 429 and cookie == ""
    assert int(headers["retry-after"]) >= 1
    body_status, _, _, body = c.req(
        "POST", "/api/login", {"Content-Type": "application/json"},
        json.dumps({"password": "pw"}),
    )
    assert body_status == 429 and json.loads(body)["retry_after"] >= 1


def test_auth_disabled_keeps_legacy_public_access(cfg, store, tmp_path, monkeypatch):
    """未配置密码时保持旧行为：所有只读端点公开。"""
    monkeypatch.setenv("MOVIEVAULT_TEMPLATE", str(REAL_TEMPLATE))
    cfg.section("auth").pop("password", None)
    cfg.section("library")["paths"] = [str(tmp_path)]
    (tmp_path / "movie.mp4").write_bytes(b"abc")
    store.upsert_local_file(LocalFile(path="movie.mp4", subject_id="42"))
    cfg.section("server")["output_dir"] = str(Path(cfg.section("storage")["data_dir"]))
    http = DoubanHTTP(cfg, sleep=lambda _: None)
    renderer = Renderer(cfg, store, {})
    renderer.render()
    engine = SyncEngine(cfg, store, http, DoubanService(cfg, store, http), renderer)
    server = WebServer(cfg, engine, renderer)
    server.port = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for _ in range(150):
        if server._httpd is not None:
            break
        time.sleep(0.02)
    c = Client(server._httpd.server_address[1])
    try:
        status, _, _, _ = c.req("GET", "/")
        assert status == 200
        status, _, _, _ = c.req("GET", "/api/movies")
        assert status == 200
        status, _, _, body = c.req("GET", "/media/42")
        assert status == 200 and body == b"abc"
    finally:
        server.shutdown()
        thread.join(timeout=5)


# ------------------------------ 媒体流与字幕 --------------------------------
def test_media_stream_range_head_and_download(player_server):
    c, _, _, _ = player_server
    _, _, cookie = c.login("pw")
    auth = {"Cookie": cookie}
    video = b"0123456789" * 200

    # 全量
    status, headers, _, body = c.req("GET", "/media/42", auth)
    assert status == 200 and body == video
    assert headers["content-type"] == "video/mp4"
    assert headers["accept-ranges"] == "bytes"
    assert headers["content-length"] == str(len(video))
    assert headers["content-disposition"].startswith("inline; filename*=UTF-8''movie.mp4")
    assert headers["x-content-type-options"] == "nosniff"

    # Range: 0-99
    status, headers, _, body = c.req("GET", "/media/42", {**auth, "Range": "bytes=0-99"})
    assert status == 206 and body == video[:100]
    assert headers["content-range"] == f"bytes 0-99/{len(video)}"
    assert headers["content-length"] == "100"

    # Range: 开区间到结尾
    status, headers, _, body = c.req("GET", "/media/42", {**auth, "Range": "bytes=1900-"})
    assert status == 206 and body == video[1900:]
    assert headers["content-range"] == f"bytes 1900-1999/{len(video)}"

    # Range: 后缀范围
    status, headers, _, body = c.req("GET", "/media/42", {**auth, "Range": "bytes=-50"})
    assert status == 206 and body == video[-50:]
    assert headers["content-range"] == "bytes 1950-1999/2000"

    # 越界 -> 416
    status, headers, _, body = c.req("GET", "/media/42", {**auth, "Range": "bytes=9999-"})
    assert status == 416 and headers["content-range"] == "bytes */2000" and body == b""

    # HEAD：有头无体
    status, headers, _, body = c.req("HEAD", "/media/42", auth)
    assert status == 200 and body == b"" and headers["content-length"] == "2000"
    status, headers, _, body = c.req("HEAD", "/media/42", {**auth, "Range": "bytes=0-9"})
    assert status == 206 and body == b"" and headers["content-range"] == "bytes 0-9/2000"

    # 下载模式
    status, headers, _, body = c.req("GET", "/media/42?download=1", auth)
    assert status == 200 and body == video
    assert headers["content-disposition"].startswith("attachment;")

    # HTTP/1.1 长连接复用：同一 TCP 连接连续发 HEAD / Range / 字幕，无需重复握手
    conn = http.client.HTTPConnection("127.0.0.1", c.port, timeout=10)
    try:
        for method, path, extra in (
            ("HEAD", "/media/42", {}),
            ("GET", "/media/42", {"Range": "bytes=0-99"}),
            ("GET", "/subtitles/42/0.vtt", {}),
        ):
            conn.request(method, path, headers={**auth, **extra})
            resp = conn.getresponse()
            data = resp.read()
            assert resp.status in (200, 206), path
            assert resp.getheader("Connection") != "close", path  # HTTP/1.1 默认保活
            if path == "/media/42" and method == "GET":
                assert data == video[:100]
            if path.startswith("/subtitles"):
                assert data.decode().startswith("WEBVTT")
    finally:
        conn.close()


def test_media_rejects_unknown_or_unsafe_ids(player_server):
    c, _, _, _ = player_server
    _, _, cookie = c.login("pw")
    auth = {"Cookie": cookie}
    for path in ("/media/999", "/media/..%2f..%2fetc%2fpasswd", "/media/a%2Fb",
                 "/media/" + "x" * 80, "/subtitles/999/0.vtt", "/subtitles/42/9.vtt",
                 "/subtitles/42/abc.vtt"):
        status, _, _, _ = c.req("GET", path, auth)
        assert status == 404, path


def test_subtitles_converted_to_webvtt(player_server):
    c, _, _, _ = player_server
    _, _, cookie = c.login("pw")
    auth = {"Cookie": cookie}
    status, headers, _, body = c.req("GET", "/subtitles/42/0.vtt", auth)
    text = body.decode("utf-8")
    assert status == 200
    assert headers["content-type"] == "text/vtt; charset=utf-8"
    assert text.startswith("WEBVTT")
    assert "00:00:01.000 --> 00:00:03.500" in text and "你好，世界" in text
    assert headers["cache-control"] == "private, max-age=300"

    status, _, _, body = c.req("GET", "/subtitles/42/1.vtt", auth)
    assert status == 200 and "Hello world" in body.decode("utf-8")


# ------------------------------ 管理/通知端点 ------------------------------
def test_sync_endpoint_with_password_enabled(player_server):
    c, _, cfg, _ = player_server  # cfg.server.api_token = "secret"
    body = json.dumps({}).encode()
    hdr = {"Content-Type": "application/json"}
    # 未登录、无 token
    status, _, _, _ = c.req("POST", "/api/sync", hdr, body)
    assert status == 401
    # 仅带管理 token（脚本场景）
    status, _, _, data = c.req("POST", "/api/sync", {**hdr, "X-Api-Token": "secret"}, body)
    assert status == 200 and "local_added" in json.loads(data)
    # 仅登录会话（网页管理员）
    login_status, _, cookie = c.login("pw")
    assert login_status == 200 and cookie.startswith("mv_session=")
    status, _, _, data = c.req("POST", "/api/sync", {**hdr, "Cookie": cookie}, body)
    assert status == 200 and "local_added" in json.loads(data)
    # 分模式同步与非法模式校验
    for mode in ("local", "online", "posters"):
        st, _, _, raw = c.req("POST", "/api/sync", {**hdr, "X-Api-Token": "secret"},
                              json.dumps({"mode": mode}).encode())
        assert st == 200 and "local_added" in json.loads(raw)
    st, _, _, raw = c.req("POST", "/api/sync", {**hdr, "X-Api-Token": "secret"},
                          json.dumps({"mode": "bogus"}).encode())
    assert st == 400 and json.loads(raw)["error"] == "invalid mode"


def test_notify_is_exempt_from_login_but_checks_token(player_server):
    c, server, cfg, _ = player_server
    cfg.section("notifier").update({"enabled": True, "notify_token": "nt", "debounce_seconds": 30})
    # 重新创建 WebServer 以读取 notifier 配置（timer 不实际触发同步）
    engine = server.engine
    srv = WebServer(cfg, engine, server.renderer)
    srv.port = 0
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    for _ in range(150):
        if srv._httpd is not None:
            break
        time.sleep(0.02)
    c2 = Client(srv._httpd.server_address[1])
    try:
        status, _, _, _ = c2.req("POST", "/api/notify", {"Content-Type": "application/json"}, b"{}")
        assert status == 401
        status, _, _, body = c2.req(
            "POST", "/api/notify",
            {"Content-Type": "application/json", "X-Notify-Token": "nt"}, b"{}",
        )
        assert status == 200 and json.loads(body)["accepted"] is True
    finally:
        srv.shutdown()
        t.join(timeout=5)


def test_login_page_works_with_lazy_renderer(player_server):
    """生产 build_app 使用 LazyRenderer（无 page_title 属性），登录页必须仍能打开。"""
    c, server, cfg, _ = player_server

    class LazyLikeRenderer:
        def render(self):
            return ""

        def data_json(self):
            return "[]"

    server.renderer = LazyLikeRenderer()
    status, _, _, body = c.req("GET", "/login?next=/")
    assert status == 200
    assert b"__PAGE_TITLE__" not in body
    assert str(cfg.section("server")["page_title"]).encode("utf-8") in body


def test_builtin_player_static_assets(player_server):
    """内置解码播放器的 JS/WASM 同源下发、MIME 正确且拒绝路径穿越。"""
    c, _, _, _ = player_server
    _, _, cookie = c.login("pw")
    auth = {"Cookie": cookie}

    status, headers, _, body = c.req("GET", "/static/movi-player/0.4.1/element.slim.global.js", auth)
    assert status == 200 and headers["content-type"] == "application/javascript; charset=utf-8"
    assert b"customElements.define" in body
    assert b"fonts.googleapis.com" not in body, "no external font stylesheet"
    assert b"return /^(ac3|eac3|ec3|ac-3|ec-3|dts|dtsc|dtse|dtsx|truehd|mlp|alac)$/.test(I2);" in body, "software decode AC3/DTS, WebCodecs for AAC"
    assert b"if (this.knownSize > 0) return this.knownSize;" in body, "skip HEAD via known size"
    assert b"let g2 = 0, C2 = false, Q2 = 0, E2 = 0, t2 = A2, s2 = true, n2 = null;" in body, "single open-ended range stream"
    assert b'Number(this.getAttribute("filesize")) > 0' in body, "filesize attribute wired"

    status, headers, _, body = c.req("GET", "/static/movi-player/0.4.1/movi.wasm", auth)
    assert status == 200 and headers["content-type"] == "application/wasm"
    assert body[:4] == b"\x00asm"

    # JASSUB 已移除：不再下发该目录任何资源
    assert c.req("GET", "/static/jassub/2.5.39/jassub.bundle.js", auth)[0] == 404

    for bad in ("/static/movi-player/0.4.1/../server.py",
                "/static/movi-player/0.4.1/unknown.js",
                "/static/movi-player/0.4.1/sub/element.slim.global.js",
                "/static/jassub/2.5.39/../server.py",
                "/static/jassub/2.5.39/unknown.wasm"):
        assert c.req("GET", bad, auth)[0] == 404, bad


def test_media_write_timeout_is_silent(player_server, monkeypatch, tmp_path):
    """取消单长连接 Range 时客户端写入超时属于正常断开，不记错误日志。"""
    _, server, _, _ = player_server
    fp = tmp_path / "clip.mp4"
    fp.write_bytes(b"x" * 2048)
    messages = []
    monkeypatch.setattr("app.server.log_line", lambda tag, msg: messages.append((tag, msg)))

    class FakeWriter:
        def write(self, chunk):
            raise TimeoutError("timed out")

    class FakeHandler:
        command = "GET"
        headers = {"Range": "bytes=0-"}
        wfile = FakeWriter()

        def send_response(self, code):
            pass

        def send_header(self, key, value):
            pass

        def end_headers(self):
            pass

    server._serve_file(FakeHandler(), fp)
    assert messages == []


def test_gzip_and_etag_304(player_server):
    """主页面/API/字幕支持 gzip 与 ETag 条件请求，未变化重载只返回 304。"""
    c, _, cfg, _ = player_server
    _, _, cookie = c.login("pw")
    auth = {"Cookie": cookie, "Accept-Encoding": "gzip"}

    status, headers, _, body = c.req("GET", "/", auth)
    assert status == 200 and headers.get("content-encoding") == "gzip"
    assert "Accept-Encoding" in headers.get("vary", "")
    assert headers.get("etag") and headers.get("cache-control") == "private, no-cache"
    assert "测试片库" in gzip.decompress(body).decode("utf-8")
    # 未变化再次访问：304 + 空响应体（替代原先每次重下 1.5MB）
    status, headers, _, body = c.req("GET", "/", {**auth, "If-None-Match": headers["etag"]})
    assert status == 304 and body == b""

    # 小响应不必 gzip（阈值以下压缩无收益），但同样支持 ETag/304
    status, headers, _, body = c.req("GET", "/api/movies", auth)
    assert status == 200 and headers.get("etag")
    if headers.get("content-encoding") == "gzip":
        body = gzip.decompress(body)
    assert isinstance(json.loads(body), list)
    status, _, _, body = c.req("GET", "/api/movies", {**auth, "If-None-Match": headers["etag"]})
    assert status == 304 and body == b""

    status, headers, _, body = c.req("GET", "/subtitles/42/0.vtt", auth)
    assert status == 200 and headers.get("etag")
    if headers.get("content-encoding") == "gzip":
        body = gzip.decompress(body)
    assert "你好" in body.decode("utf-8")
    status, _, _, body = c.req("GET", "/subtitles/42/0.vtt", {**auth, "If-None-Match": headers["etag"]})
    assert status == 304 and body == b""


def test_versioned_poster_immutable_and_static_etag(player_server):
    """版本化海报可永久缓存；海报更新后 URL 变化即失效；静态资源带 ETag。"""
    c, _, cfg, _ = player_server
    _, _, cookie = c.login("pw")
    auth = {"Cookie": cookie}
    poster = Path(cfg.section("storage")["poster_dir"]) / "42.webp"
    ver = str(poster.stat().st_mtime_ns)

    status, headers, _, body = c.req("GET", f"/posters/42.webp?v={ver}", auth)
    assert status == 200 and body == FAKE_POSTER
    assert headers["cache-control"] == "private, max-age=31536000, immutable"
    assert headers.get("etag")
    status, _, _, body = c.req("GET", f"/posters/42.webp?v={ver}",
                               {**auth, "If-None-Match": headers["etag"]})
    assert status == 304 and body == b""
    # 无版本 / 旧版本 URL 仍安全可访问，但不做 immutable 长缓存
    status, headers, _, _ = c.req("GET", "/posters/42.webp", auth)
    assert status == 200 and headers["cache-control"] == "private, no-cache"
    status, headers, _, _ = c.req("GET", "/posters/42.webp?v=outdated", auth)
    assert status == 200 and headers["cache-control"] == "private, no-cache"

    status, headers, _, body = c.req("GET", "/static/movi-player/0.4.1/LICENSE",
                                     {**auth, "Accept-Encoding": "gzip"})
    assert status == 200 and headers.get("content-encoding") == "gzip"
    assert headers.get("etag") and "max-age=604800" in headers["cache-control"]
    status, _, _, body = c.req("GET", "/static/movi-player/0.4.1/LICENSE",
                               {**auth, "Accept-Encoding": "gzip", "If-None-Match": headers["etag"]})
    assert status == 304 and body == b""


def test_strict_post_input_validation_and_no_store_auth(player_server):
    """非法 Content-Length / force 被拒绝，登录响应不缓存。"""
    c, _, _, _ = player_server
    status, headers, _, _ = c.req("POST", "/api/login", {"Content-Length": "-1"})
    assert status == 400
    status, headers, _, _ = c.req("POST", "/api/login", {"Content-Length": "abc"})
    assert status == 400
    status, headers, _ = c.login("wrong")
    assert status == 401 and headers.get("cache-control") == "no-store"
    status, headers, cookie = c.login("pw")
    assert status == 200 and headers.get("cache-control") == "no-store"
    status, headers, _, _ = c.req("POST", "/api/logout", {"Cookie": cookie})
    assert status == 200 and headers.get("cache-control") == "no-store"
    status, _, _, _ = c.req("POST", "/api/sync",
                            {"Cookie": cookie, "Content-Type": "application/json"},
                            json.dumps({"force": "false"}))
    assert status == 400
