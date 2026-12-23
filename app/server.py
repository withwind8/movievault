"""Web 服务（标准库 http.server，零框架依赖）。

端点：
- GET  /                    电影库主页
- GET  /posters/{sid}.webp  海报文件（从 poster_dir 读取）
- GET  /api/status          同步状态与统计
- GET  /api/movies          电影数据 JSON
- POST /api/sync            手动触发同步（需 token 鉴权，若配置了 api_token）
- POST /api/notify          文件变化通知钩子（可选，debounce 后触发增量同步）
- GET  /api/health          健康检查

线程模型：ThreadingHTTPServer；同步由 SyncEngine 内部锁保证互斥。
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from .config import Config
from .logutil import log as log_line
from .renderer import Renderer
from .sync import SyncEngine


class ClientDisconnected(Exception):
    """客户端在响应写完前主动断开（浏览器取消加载图片/页面等正常现象）。"""


class _HTTPServer(ThreadingHTTPServer):
    """抑制客户端断开时的堆栈刷屏，其余异常只记一行摘要。"""

    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        log_line("web", f"连接处理异常 {client_address[0]}: {exc!r}")


class WebServer:
    def __init__(self, cfg: Config, engine: SyncEngine, renderer: Renderer):
        self.cfg = cfg
        self.engine = engine
        self.renderer = renderer
        srv = cfg.section("server")
        self.host = str(srv.get("host", "0.0.0.0"))
        self.port = int(srv.get("port", 8080))
        self.api_token = str(srv.get("api_token", "") or "")
        self.poster_dir = Path(str(cfg.section("storage").get("poster_dir", "/data/posters")))
        notifier = cfg.section("notifier")
        self.notify_path = str(notifier.get("webhook_path", "/api/notify"))
        self.notify_token = str(notifier.get("notify_token", "") or "")
        self.debounce = float(notifier.get("debounce_seconds", 8))
        self.notify_enabled = bool(notifier.get("enabled", False))
        self._notify_timer: Optional[threading.Timer] = None
        self._notify_lock = threading.Lock()
        self._shutdown_lock = threading.Lock()
        self._httpd: Optional[ThreadingHTTPServer] = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "MovieVault/1.0"

            def log_message(self, fmt: str, *args: Any) -> None:
                # 简化日志，避免每个静态请求刷屏
                if args and str(args[1]).startswith("5"):
                    outer._log(f"HTTP {args[1]} {self.path}")

            def do_GET(self) -> None:  # noqa: N802
                outer.handle_get(self)

            def do_POST(self) -> None:  # noqa: N802
                outer.handle_post(self)

        self._Handler = Handler

    def _log(self, msg: str) -> None:
        log_line("web", msg)

    def _send(self, h: "BaseHTTPRequestHandler", code: int, body: bytes,
              ctype: str = "text/html; charset=utf-8", extra: Optional[Dict[str, str]] = None) -> None:
        try:
            h.send_response(code)
            h.send_header("Content-Type", ctype)
            h.send_header("Content-Length", str(len(body)))
            h.send_header("Cache-Control", "no-cache")
            for k, v in (extra or {}).items():
                h.send_header(k, v)
            h.end_headers()
            if body:
                h.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise ClientDisconnected from exc

    def _json(self, h: "BaseHTTPRequestHandler", code: int, obj: Any) -> None:
        self._send(h, code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _authorized(self, h: "BaseHTTPRequestHandler") -> bool:
        if not self.api_token:
            return True
        provided = h.headers.get("X-Api-Token", "") or ""
        return hmac.compare_digest(provided, self.api_token)

    def handle_get(self, h: "BaseHTTPRequestHandler") -> None:
        path = urlparse(h.path).path
        try:
            if path in ("/", "/index.html"):
                fp = self.renderer.output_path
                if not fp.exists():
                    self.renderer.render()
                self._send(h, 200, fp.read_bytes())
            elif path.startswith("/posters/"):
                name = os.path.basename(path)
                if not name.endswith(".webp") or "/" in name:
                    self._send(h, 404, b"not found", "text/plain")
                    return
                fp = self.poster_dir / name
                if fp.exists() and fp.stat().st_size > 0:
                    self._send(h, 200, fp.read_bytes(), "image/webp", {"Cache-Control": "public, max-age=86400"})
                else:
                    self._send(h, 404, b"not found", "text/plain")
            elif path == "/api/status":
                self._json(h, 200, self.engine.status())
            elif path == "/api/movies":
                self._send(h, 200, self.renderer.data_json().encode("utf-8"), "application/json; charset=utf-8")
            elif path == "/api/health":
                self._json(h, 200, {"ok": True, "running": self.engine.running})
            else:
                self._send(h, 404, b"not found", "text/plain")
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

    def handle_post(self, h: "BaseHTTPRequestHandler") -> None:
        path = urlparse(h.path).path
        try:
            length = int(h.headers.get("Content-Length", 0) or 0)
            if length > 65536:
                self._json(h, 413, {"error": "payload too large"})
                return
            body = h.rfile.read(length) if length > 0 else b""
            payload: Dict[str, Any] = {}
            if body:
                try:
                    payload = json.loads(body.decode("utf-8", "ignore"))
                except ValueError:
                    payload = {}
            if path == "/api/sync":
                if not self._authorized(h):
                    self._json(h, 401, {"error": "unauthorized"})
                    return
                force = bool(payload.get("force", False))
                outcome = self.engine.run(force=force)
                self._json(h, 200 if outcome.ok else 500, outcome.report.as_dict())
            elif path == "/api/notify" and self.notify_enabled:
                if self.notify_token and not hmac.compare_digest(
                    h.headers.get("X-Notify-Token", "") or "", self.notify_token
                ):
                    self._json(h, 401, {"error": "unauthorized"})
                    return
                self._schedule_notify()
                self._json(h, 200, {"accepted": True, "debounce_seconds": self.debounce})
            else:
                self._send(h, 404, b"not found", "text/plain")
        except ClientDisconnected:
            return
        except Exception as exc:  # noqa: BLE001
            self._log(f"POST {path} 处理失败: {exc!r}")
            try:
                self._json(h, 500, {"error": "internal error"})
            except ClientDisconnected:
                pass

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

    def serve_forever(self) -> None:
        httpd = _HTTPServer((self.host, self.port), self._Handler)
        httpd.daemon_threads = True
        with self._shutdown_lock:
            self._httpd = httpd
        self._log(f"监听 http://{self.host}:{self.port}")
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
