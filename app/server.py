"""Web 服务（标准库 http.server，零框架依赖）。

端点：
- GET  /                         电影库主页（需登录）
- GET  /login                    登录页（公开）
- POST /api/login                密码登录，签发会话 Cookie（公开，带失败限速）
- POST /api/logout               退出登录（清除 Cookie）
- GET  /posters/{sid}.webp       海报文件（需登录）
- GET  /api/status               同步状态与统计（需登录）
- GET  /api/data-version         轻量数据摘要，供前端轮询变更（需登录）
- GET  /api/movies               电影数据 JSON（需登录）
- GET  /media/{sid}              影片文件流，支持 Range / HEAD / ?download=1（需登录）
- GET  /static/movi-player/...   内置解码播放器静态资源（JS/WASM，需登录）
- GET  /subtitles/{sid}/{n}.vtt  字幕（服务端转 WebVTT，需登录）
- GET  /icon.svg 等               站点图标与 Web App Manifest（公开，登录页也需使用）
- POST /api/sync                 手动触发同步（X-Api-Token 或已登录会话）
- POST /api/notify               文件变化通知钩子（可选，靠 notify_token，免登录）
- GET  /api/health               健康检查（公开，供容器健康探针使用）

线程模型：ThreadingHTTPServer；同步由 SyncEngine 内部锁保证互斥。
登录鉴权：配置 auth.password 后启用；会话为 HMAC 签名的 HttpOnly Cookie。
"""
from __future__ import annotations

import gzip
import hashlib
import hmac
import html as html_lib
import ipaddress
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

from . import __version__
from .auth import AuthManager
from .config import Config
from .http_client import image_mime
from .logutil import log as log_line
from .media import (
    RangeError,
    guess_video_mime,
    parse_range,
    resolve_subtitle,
    safe_local_path,
    subtitle_to_vtt,
)
from .renderer import Renderer
from .sync import SyncEngine

MAX_SUBTITLE_BYTES = 8 * 1024 * 1024
STREAM_CHUNK = 64 * 1024
# 文本/脚本/JSON/字幕/WASM 需要 gzip；海报与视频本身已压缩，不重复压缩
_COMPRESSIBLE_TYPES = frozenset({
    "text/html", "text/css", "text/plain", "application/json",
    "application/javascript", "text/javascript", "text/vtt",
    "image/svg+xml", "application/wasm",
})
_GZIP_CACHE_MAX = 12
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SUB_RE = re.compile(r"^/subtitles/([A-Za-z0-9_-]{1,64})/(\d{1,3})\.vtt$")
_STATIC_ROOT = Path(__file__).resolve().parent / "static"
# 品牌图标与登录页共用，因此无需登录即可访问（不含任何私有数据）
_PUBLIC_ICONS = {
    "/icon.svg": ("image/svg+xml; charset=utf-8", "icon.svg"),
    "/icon-192.png": ("image/png", "icon-192.png"),
    "/icon-512.png": ("image/png", "icon-512.png"),
    "/apple-touch-icon.png": ("image/png", "apple-touch-icon.png"),
    "/favicon.ico": ("image/x-icon", "favicon.ico"),
}
_STATIC_ASSETS = {
    "/static/movi-player/0.4.1/": (
        "movi-player/0.4.1",
        {
            "element.slim.global.js": "application/javascript; charset=utf-8",
            "movi.wasm": "application/wasm",
            "LICENSE": "text/plain; charset=utf-8",
        },
    ),
}


class ClientDisconnected(Exception):
    """客户端在响应写完前主动断开（浏览器取消加载/拖动进度等正常现象）。"""


def _parse_ip(raw: str) -> Optional[str]:
    """规范化日志/转发头中的单个 IP（支持 ``[IPv6]:端口``、``IPv4:端口`` 与引号）。"""
    text = str(raw or "").strip().strip('"')
    if not text:
        return None
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        host = text[1:end]
    elif text.count(":") == 1 and "." in text:
        host = text.rsplit(":", 1)[0]
    else:
        host = text
    host = host.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return str(addr)


def _is_internal_ip(ip: str) -> bool:
    """回环 / 私网 / 链路本地地址：Docker 网关、本机或局域网反代通常落在这些网段。"""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


class _HTTPServer(ThreadingHTTPServer):
    """抑制客户端断开时的堆栈刷屏，其余异常只记一行摘要。"""

    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        log_line("web", f"连接处理异常 {client_address[0]}: {exc!r}")


class WebServer:
    _SEC_HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "same-origin",
        "Content-Security-Policy": (
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
            "worker-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'"
        ),
    }

    def __init__(self, cfg: Config, engine: SyncEngine, renderer: Renderer):
        self.cfg = cfg
        self.engine = engine
        self.renderer = renderer
        srv = cfg.section("server")
        self.host = str(srv.get("host", "0.0.0.0"))
        self.port = int(srv.get("port", 8080))
        self.api_token = str(srv.get("api_token", "") or "")
        self.page_title = str(srv.get("page_title", "私人电影库"))
        self.poster_dir = Path(str(cfg.section("storage").get("poster_dir", "/data/posters")))
        self.auth = AuthManager(cfg)
        self.lib_paths = [str(p) for p in (cfg.section("library").get("paths", []) or [])]
        self.login_template_path = Path(
            os.environ.get("MOVIEVAULT_LOGIN_TEMPLATE")
            or str(Path(__file__).resolve().parent / "templates" / "login.html")
        )
        notifier = cfg.section("notifier")
        self.notify_path = str(notifier.get("webhook_path", "/api/notify"))
        self.notify_token = str(notifier.get("notify_token", "") or "")
        self.debounce = float(notifier.get("debounce_seconds", 8))
        self.notify_enabled = bool(notifier.get("enabled", False))
        self._notify_timer: Optional[threading.Timer] = None
        self._notify_lock = threading.Lock()
        self._shutdown_lock = threading.Lock()
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._gzip_cache: "OrderedDict[bytes, bytes]" = OrderedDict()
        self._gzip_lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = f"MovieVault/{__version__}"
            # 复用 TCP 连接：字幕/静态/API 与 seek 后的新 Range 不必每次重新握手
            protocol_version = "HTTP/1.1"
            timeout = 20  # 空闲保活连接 20 秒后由服务端关闭，避免线程长期占用

            def log_message(self, fmt: str, *args: Any) -> None:
                # 简化日志，避免每个静态请求刷屏
                if args and str(args[1]).startswith("5"):
                    outer._log(f"HTTP {args[1]} {self.path}")

            def do_GET(self) -> None:  # noqa: N802
                outer.handle_get(self)

            def do_HEAD(self) -> None:  # noqa: N802
                outer.handle_get(self)

            def do_POST(self) -> None:  # noqa: N802
                outer.handle_post(self)

        self._Handler = Handler

    def _log(self, msg: str) -> None:
        log_line("web", msg)

    # ------------------------------ 响应工具 ------------------------------
    @staticmethod
    def _header(h: "BaseHTTPRequestHandler", name: str, default: str = "") -> str:
        hdrs = getattr(h, "headers", None)
        if hdrs is None:
            return default
        try:
            return hdrs.get(name, default) or default
        except (AttributeError, TypeError):
            return default

    @classmethod
    def _etag_match(cls, h: "BaseHTTPRequestHandler", etag: str) -> bool:
        inm = cls._header(h, "If-None-Match")
        if not inm:
            return False
        return inm.strip() == "*" or any(p.strip() == etag for p in inm.split(","))

    @staticmethod
    def _digest_etag(body: bytes) -> str:
        return '"' + hashlib.blake2b(body, digest_size=10).hexdigest() + '"'

    @staticmethod
    def _file_etag(st: os.stat_result) -> str:
        return f'"{st.st_mtime_ns}-{st.st_size}"'

    def _gzip(self, body: bytes) -> bytes:
        """压缩结果按内容摘要缓存，避免每次请求重复压缩 1MB 级页面。"""
        digest = hashlib.blake2b(body, digest_size=12).digest()
        with self._gzip_lock:
            hit = self._gzip_cache.get(digest)
            if hit is not None:
                self._gzip_cache.move_to_end(digest)
                return hit
        out = gzip.compress(body, compresslevel=6)
        with self._gzip_lock:
            self._gzip_cache[digest] = out
            self._gzip_cache.move_to_end(digest)
            while len(self._gzip_cache) > _GZIP_CACHE_MAX:
                self._gzip_cache.popitem(last=False)
        return out

    def _send_304(self, h: "BaseHTTPRequestHandler", extra: Dict[str, str]) -> None:
        try:
            h.send_response(304)
            h.send_header("Cache-Control", extra.get("Cache-Control", "no-cache"))
            if "ETag" in extra:
                h.send_header("ETag", extra["ETag"])
            if "Vary" in extra:
                h.send_header("Vary", extra["Vary"])
            for k, v in self._SEC_HEADERS.items():
                h.send_header(k, v)
            h.end_headers()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise ClientDisconnected from exc

    def _send(self, h: "BaseHTTPRequestHandler", code: int, body: bytes,
              ctype: str = "text/html; charset=utf-8",
              extra: Optional[Dict[str, str]] = None,
              etag: Optional[str] = None) -> None:
        extra = dict(extra or {})
        cache = extra.pop("Cache-Control", "no-cache")
        if etag:
            extra.setdefault("ETag", etag)
        mime = ctype.split(";", 1)[0].strip().lower()
        compressible = mime in _COMPRESSIBLE_TYPES
        vary = extra.get("Vary", "")
        if compressible and "Accept-Encoding" not in vary:
            vary = (vary + ", Accept-Encoding").strip(", ")
        if vary:
            extra["Vary"] = vary
        if etag and self._etag_match(h, etag):
            self._send_304(h, {"Cache-Control": cache, **extra})
            return
        if compressible and "gzip" in self._header(h, "Accept-Encoding").lower() \
                and "Content-Encoding" not in extra and len(body) >= 512:
            body = self._gzip(body)
            extra["Content-Encoding"] = "gzip"
        try:
            h.send_response(code)
            h.send_header("Content-Type", ctype)
            h.send_header("Content-Length", str(len(body)))
            h.send_header("Cache-Control", cache)
            for k, v in self._SEC_HEADERS.items():
                h.send_header(k, v)
            for k, v in extra.items():
                h.send_header(k, v)
            h.end_headers()
            if body and getattr(h, "command", "GET") != "HEAD":
                h.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise ClientDisconnected from exc

    def _json(self, h: "BaseHTTPRequestHandler", code: int, obj: Any,
              extra: Optional[Dict[str, str]] = None) -> None:
        self._send(h, code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", extra)

    def _not_found(self, h: "BaseHTTPRequestHandler") -> None:
        self._send(h, 404, b"not found", "text/plain")

    # ------------------------------ 鉴权 ----------------------------------
    def _is_logged_in(self, h: "BaseHTTPRequestHandler") -> bool:
        if not self.auth.enabled:
            return True
        return self.auth.is_authenticated(h.headers.get("Cookie", "") or "")

    def _authorized(self, h: "BaseHTTPRequestHandler") -> bool:
        """管理令牌校验；启用登录且未配置 api_token 时不再无条件放行。"""
        if not self.api_token:
            return not self.auth.enabled
        provided = h.headers.get("X-Api-Token", "") or ""
        return hmac.compare_digest(provided, self.api_token)

    def _client_ip(self, h: "BaseHTTPRequestHandler") -> str:
        """真实客户端 IP：直连取对端地址；经 Docker 网关 / 本机反代时取转发头。

        - Docker 端口映射会把容器看到的来源地址统一改写成网桥网关（如 172.18.0.1），
          本机反向代理则从回环/私网地址连入；只有这类可信来源才采信转发头，
          避免公网直连客户端伪造 ``X-Forwarded-For`` 绕过失败限速或污染日志。
        - 经反代时优先解析 ``X-Forwarded-For``（多级代理从右向左跳过内网代理地址，
          取第一个外部地址；全为内网地址时取最左端客户端），否则回退 ``X-Real-IP``。
        - 无转发头的直连请求（含 host 网络模式）直接返回真实对端地址。
        """
        addr = getattr(h, "client_address", None)
        raw_peer = str(addr[0]) if isinstance(addr, (tuple, list)) and addr else "unknown"
        peer = _parse_ip(raw_peer)
        if peer is None or not _is_internal_ip(peer):
            return raw_peer
        headers = getattr(h, "headers", None)
        if headers is None:
            return peer
        xff_values = []
        get_all = getattr(headers, "get_all", None)
        if callable(get_all):
            xff_values = get_all("X-Forwarded-For") or []
        if not xff_values:
            single = headers.get("X-Forwarded-For", "") or ""
            if single:
                xff_values = [single]
        chain = []
        for value in xff_values:
            for part in str(value).split(","):
                ip = _parse_ip(part)
                if ip:
                    chain.append(ip)
        for candidate in reversed(chain):
            if not _is_internal_ip(candidate):
                return candidate
        if chain:
            return chain[0]
        real_ip = _parse_ip(headers.get("X-Real-IP", "") or "")
        if real_ip:
            return real_ip
        return peer

    def _login_page_html(self) -> bytes:
        try:
            raw = self.login_template_path.read_text(encoding="utf-8")
        except OSError:
            raw = DEFAULT_LOGIN_HTML
        title = html_lib.escape(self.page_title)
        return raw.replace("__PAGE_TITLE__", title).encode("utf-8")

    # ------------------------------ GET -----------------------------------
    def handle_get(self, h: "BaseHTTPRequestHandler") -> None:
        parsed = urlparse(h.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path == "/api/health":
                self._json(h, 200, {"ok": True, "running": self.engine.running},
                           {"Cache-Control": "no-store"})
                return
            if path == "/login":
                self._send_login(h)
                return
            if path in _PUBLIC_ICONS:
                self._serve_icon(h, path)
                return
            if path == "/manifest.webmanifest":
                self._serve_manifest(h)
                return
            # 登录校验：除登录页、图标与健康检查外全部需要会话
            if not self._is_logged_in(h):
                if path in ("/", "/index.html"):
                    self._redirect(h, "/login?next=/")
                else:
                    self._json(h, 401, {"error": "login_required"})
                return
            if path in ("/", "/index.html"):
                fp = self.renderer.output_path
                if not fp.exists():
                    self.renderer.render()
                body = fp.read_bytes()
                # 页面与内嵌数据同源：同步重建文件后 ETag 变化，浏览器立即取新版；
                # 未变化时 304 只需 ~85B，gzip 下首次加载也大幅缩小。
                self._send(h, 200, body, "text/html; charset=utf-8",
                           {"Cache-Control": "private, no-cache"},
                           etag=self._file_etag(fp.stat()))
            elif path.startswith("/posters/"):
                name = os.path.basename(path)
                if not name.endswith(".webp") or "/" in name:
                    self._not_found(h)
                    return
                fp = self.poster_dir / name
                if fp.is_file() and fp.stat().st_size > 0:
                    st = fp.stat()
                    etag = self._file_etag(st)
                    ver = (query.get("v", [""])[0] or "")
                    # 版本化 URL（?v=mtime_ns）可永久缓存；海报重下后 URL 变化即自动失效
                    cache = ("private, max-age=31536000, immutable"
                             if ver == str(st.st_mtime_ns) else "private, no-cache")
                    data = fp.read_bytes()
                    ctype = image_mime(data, min_bytes=1)
                    if ctype:
                        self._send(h, 200, data, ctype, {"Cache-Control": cache}, etag=etag)
                        return
                self._not_found(h)
            elif path == "/api/status":
                self._json(h, 200, self.engine.status(), {"Cache-Control": "no-store"})
            elif path == "/api/data-version":
                # 轻量版本探测：仅返回数据摘要，前端据此决定是否拉取完整 /api/movies
                self._json(h, 200, self.renderer.data_version(), {"Cache-Control": "no-store"})
            elif path == "/api/movies":
                data = self.renderer.data_json().encode("utf-8")
                self._send(h, 200, data, "application/json; charset=utf-8",
                           {"Cache-Control": "private, no-cache"},
                           etag=self.renderer.data_version()["etag"])
            elif path.startswith("/media/"):
                self._serve_media(h, path, query)
            elif any(path.startswith(p) for p in _STATIC_ASSETS):
                self._serve_static(h, path)
            elif _SUB_RE.match(path):
                self._serve_subtitle(h, path)
            else:
                self._not_found(h)
        except ClientDisconnected:
            # 客户端已断开，无需再尝试写 500（否则会引发二次 BrokenPipe）
            return
        except Exception as exc:  # noqa: BLE001
            # 细节只写日志，不返回给客户端（避免泄露内部路径/异常信息）
            self._log(f"GET {path} 处理失败: {exc!r}")
            try:
                self._json(h, 500, {"error": "internal error"})
            except ClientDisconnected:
                pass

    def _serve_icon(self, h: "BaseHTTPRequestHandler", path: str) -> None:
        ctype, name = _PUBLIC_ICONS[path]
        fp = _STATIC_ROOT / "icons" / name
        if not fp.is_file():
            self._not_found(h)
            return
        try:
            data = fp.read_bytes()
        except OSError:
            self._not_found(h)
            return
        self._send(h, 200, data, ctype,
                   {"Cache-Control": "public, max-age=604800"},
                   etag=self._file_etag(fp.stat()))

    def _serve_manifest(self, h: "BaseHTTPRequestHandler") -> None:
        title = self.page_title
        manifest = {
            "name": title,
            "short_name": title[:12],
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#0e1014",
            "theme_color": "#0e1014",
            "icons": [
                {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
                {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            ],
        }
        self._json(h, 200, manifest, {"Cache-Control": "public, max-age=3600"})

    def _redirect(self, h: "BaseHTTPRequestHandler", location: str) -> None:
        self._send(h, 302, b"", "text/plain", {"Location": location, "Cache-Control": "no-store"})

    def _send_login(self, h: "BaseHTTPRequestHandler") -> None:
        if self._is_logged_in(h):
            self._redirect(h, "/")
            return
        self._send(h, 200, self._login_page_html(), "text/html; charset=utf-8",
                   {"Cache-Control": "no-store"})

    # ------------------------------ POST ----------------------------------
    def handle_post(self, h: "BaseHTTPRequestHandler") -> None:
        path = urlparse(h.path).path
        try:
            try:
                length = int(h.headers.get("Content-Length", 0) or 0)
            except ValueError:
                self._json(h, 400, {"error": "invalid content-length"})
                return
            if length < 0:
                self._json(h, 400, {"error": "invalid content-length"})
                return
            if length > 65536:
                self._json(h, 413, {"error": "payload too large"})
                return
            body = h.rfile.read(length) if length > 0 else b""
            payload: Dict[str, Any] = {}
            if body:
                try:
                    loaded = json.loads(body.decode("utf-8", "ignore"))
                    if isinstance(loaded, dict):
                        payload = loaded
                except ValueError:
                    payload = {}
            if path == "/api/login":
                self._handle_login(h, payload)
            elif path == "/api/logout":
                self._json(h, 200, {"ok": True},
                           {"Set-Cookie": self.auth.cookie_header(None),
                            "Cache-Control": "no-store"})
            elif path == self.notify_path and self.notify_enabled:
                if self.notify_token and not hmac.compare_digest(
                    h.headers.get("X-Notify-Token", "") or "", self.notify_token
                ):
                    self._json(h, 401, {"error": "unauthorized"})
                    return
                self._schedule_notify()
                self._json(h, 200, {"accepted": True, "debounce_seconds": self.debounce})
            elif path == "/api/sync":
                allowed = self._authorized(h) or (self.auth.enabled and self._is_logged_in(h))
                if not allowed:
                    self._json(h, 401, {"error": "unauthorized"})
                    return
                force = payload.get("force", False)
                if not isinstance(force, bool):
                    self._json(h, 400, {"error": "invalid force"})
                    return
                mode = str(payload.get("mode", "all") or "all")
                if mode not in ("all", "local", "online", "posters"):
                    self._json(h, 400, {"error": "invalid mode"})
                    return
                outcome = self.engine.run(force=force, mode=mode)
                self._json(h, 200 if outcome.ok else 500, outcome.report.as_dict())
            else:
                self._not_found(h)
        except ClientDisconnected:
            return
        except Exception as exc:  # noqa: BLE001
            self._log(f"POST {path} 处理失败: {exc!r}")
            try:
                self._json(h, 500, {"error": "internal error"})
            except ClientDisconnected:
                pass

    def _handle_login(self, h: "BaseHTTPRequestHandler", payload: Dict[str, Any]) -> None:
        if not self.auth.enabled:
            self._json(h, 200, {"ok": True}, {"Cache-Control": "no-store"})
            return
        ip = self._client_ip(h)
        wait = self.auth.throttle.retry_after(ip)
        if wait > 0:
            self._json(h, 429, {"error": "too_many_attempts", "retry_after": int(wait) + 1},
                       {"Retry-After": str(int(wait) + 1), "Cache-Control": "no-store"})
            return
        provided = payload.get("password", "")
        if not isinstance(provided, str) or not self.auth.check_password(provided):
            locked = self.auth.throttle.record_failure(ip)
            suffix = f"，锁定 {int(locked)}s" if locked else ""
            log_line("auth", f"登录失败 {ip}{suffix}")
            self._json(h, 401, {"error": "invalid_password"}, {"Cache-Control": "no-store"})
            return
        self.auth.throttle.record_success(ip)
        token = self.auth.issue_token()
        log_line("auth", f"登录成功 {ip}")
        self._json(h, 200, {"ok": True},
                   {"Set-Cookie": self.auth.cookie_header(token), "Cache-Control": "no-store"})

    # ------------------------------ 媒体与字幕 -----------------------------
    def _resolve_media(self, sid: str) -> Optional[Path]:
        """按 subject_id 查 DB 登记的本地文件，并校验落在库目录内。"""
        if not sid or not _SID_RE.match(sid):
            return None
        try:
            files = self.engine.store.local_files_for_sid(sid)
        except Exception:  # noqa: BLE001
            return None
        for lf in files:
            target = safe_local_path(self.lib_paths, lf.path)
            if target is not None:
                return target
        return None

    def _serve_static(self, h: "BaseHTTPRequestHandler", path: str) -> None:
        """下发内置解码播放器所需的同源静态资源（白名单，防路径穿越）。"""
        for prefix, (subdir, types) in _STATIC_ASSETS.items():
            if path.startswith(prefix):
                name = path[len(prefix):]
                ctype = types.get(name)
                fp = _STATIC_ROOT / subdir / name
                break
        else:
            self._not_found(h)
            return
        if not ctype or "/" in name or "\\" in name:
            self._not_found(h)
            return
        if not fp.is_file():
            self._not_found(h)
            return
        try:
            data = fp.read_bytes()
        except OSError:
            self._not_found(h)
            return
        self._send(h, 200, data, ctype,
                   {"Cache-Control": "private, max-age=604800"},
                   etag=self._file_etag(fp.stat()))

    def _serve_media(self, h: "BaseHTTPRequestHandler", path: str,
                     query: Dict[str, list]) -> None:
        sid = path[len("/media/"):].strip("/")
        target = self._resolve_media(sid)
        if target is None:
            self._not_found(h)
            return
        download = (query.get("download", [""])[0] in ("1", "true", "yes"))
        self._serve_file(h, target, download=download)

    def _serve_file(self, h: "BaseHTTPRequestHandler", fp: Path, *, download: bool = False) -> None:
        """流式发送文件，支持单段 Range（206）/ 416 / HEAD。"""
        try:
            st = fp.stat()
            size = st.st_size
        except OSError:
            self._not_found(h)
            return
        try:
            rng = parse_range(h.headers.get("Range"), size)
        except RangeError:
            try:
                h.send_response(416)
                h.send_header("Content-Range", f"bytes */{size}")
                h.send_header("Content-Length", "0")
                for k, v in self._SEC_HEADERS.items():
                    h.send_header(k, v)
                h.end_headers()
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if rng is None:
            code, start, end = 200, 0, size - 1
        else:
            code, start, end = 206, rng[0], rng[1]
        length = max(0, end - start + 1)
        disp = "attachment" if download else "inline"
        ctype = guess_video_mime(fp)
        try:
            h.send_response(code)
            h.send_header("Content-Type", ctype)
            h.send_header("Content-Length", str(length))
            h.send_header("Cache-Control", "private, no-store" if download else "private, max-age=3600")
            for k, v in self._SEC_HEADERS.items():
                h.send_header(k, v)
            h.send_header("Accept-Ranges", "bytes")
            h.send_header("Content-Disposition", f"{disp}; filename*=UTF-8''{quote(fp.name)}")
            h.send_header("Last-Modified", formatdate(st.st_mtime, usegmt=True))
            if code == 206:
                h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            h.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            return

        if getattr(h, "command", "GET") == "HEAD" or length == 0:
            return
        try:
            with open(fp, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(STREAM_CHUNK, remaining))
                    if not chunk:
                        break
                    h.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            # 拖动进度条、取消长连接或关闭播放器导致写入超时/断开：正常现象，静默结束
            return
        except OSError as exc:
            self._log(f"读取媒体失败 {fp.name}: {exc!r}")

    def _serve_subtitle(self, h: "BaseHTTPRequestHandler", path: str) -> None:
        m = _SUB_RE.match(path)
        if not m:
            self._not_found(h)
            return
        sid, index = m.group(1), int(m.group(2))
        video = self._resolve_media(sid)
        if video is None:
            self._not_found(h)
            return
        sub_path = resolve_subtitle(video, index)
        if sub_path is None:
            self._not_found(h)
            return
        try:
            if sub_path.stat().st_size > MAX_SUBTITLE_BYTES:
                self._json(h, 413, {"error": "subtitle too large"})
                return
            vtt = subtitle_to_vtt(sub_path.read_bytes(), sub_path.suffix)
        except OSError:
            self._not_found(h)
            return
        vtt_bytes = vtt.encode("utf-8")
        self._send(h, 200, vtt_bytes, "text/vtt; charset=utf-8",
                   {"Cache-Control": "private, max-age=300"},
                   etag=self._digest_etag(vtt_bytes))

    # ------------------------------ 通知合并 -------------------------------
    def _schedule_notify(self) -> None:
        """合并短时间内的多次文件变化通知，只触发一次同步。"""
        with self._notify_lock:
            if self._notify_timer is not None:
                self._notify_timer.cancel()

            def fire() -> None:
                self._log("文件变化通知 -> 触发增量同步")
                self.engine.run(force=False)
                with self._notify_lock:
                    self._notify_timer = None

            timer = threading.Timer(self.debounce, fire)
            timer.daemon = True
            self._notify_timer = timer
            timer.start()

    # ------------------------------ 生命周期 -------------------------------
    def serve_forever(self) -> None:
        httpd = _HTTPServer((self.host, self.port), self._Handler)
        httpd.daemon_threads = True
        with self._shutdown_lock:
            self._httpd = httpd
        auth_state = "已启用访问登录" if self.auth.enabled else "未设置访问密码"
        self._log(f"监听 http://{self.host}:{self.port}（{auth_state}）")
        try:
            httpd.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            pass
        finally:
            # serve_forever 已退出，此处只释放监听套接字；避免与外部 shutdown()
            # 并发调用 self.shutdown() 造成 _httpd 竞态置空。
            with self._shutdown_lock:
                if self._httpd is httpd:
                    self._httpd = None
            httpd.server_close()

    def shutdown(self) -> None:
        with self._shutdown_lock:
            httpd = self._httpd
            self._httpd = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()


# 登录模板缺失时的最小兜底页（主模板见 app/templates/login.html）
DEFAULT_LOGIN_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>登录</title>
<link rel="icon" type="image/svg+xml" href="/icon.svg">
<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png"></head>
<body><h1>请登录</h1><form id="f"><input id="p" type="password" autocomplete="current-password">
<button type="submit">登录</button><p id="e"></p></form><script>
document.getElementById('f').addEventListener('submit', async e => {
  e.preventDefault();
  const r = await fetch('/api/login', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({password: document.getElementById('p').value})});
  if (r.ok) location.href = '/'; else document.getElementById('e').textContent = '密码错误';
});
</script></body></html>"""
