"""带反爬治理的 HTTP 客户端。

把豆瓣接口的反爬应对经验固化为统一策略：

1. UA 轮换：每类端点使用匹配的 UA + Referer（rexxar 用移动端，abstract/web 用桌面端）。
2. 随机参数：abstract 等接口加 ``&_=<rand>`` 规避缓存与部分限流判定。
3. 请求节奏：每次请求后按 request_delay ± jitter 休眠，全局串行，避免并发触发封禁。
4. 指数退避：遇到 403/429/5xx/超时按 backoff_base * 2^n + 抖动重试。
5. 熔断冷却：连续"空结果/限流"达到阈值后整体冷却 circuit_cooldown 秒，防止 IP 被封死。
6. 结果分级：区分"网络错误(None)"与"业务空结果([])"，让上层决定是否落盘（失败不写缓存）。

所有策略参数来自 config.network，可用环境变量覆盖，便于不同网络环境调优。
"""
from __future__ import annotations

import json
import os
import random
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, TypeVar

from .config import Config
from .logutil import log as log_line

T = TypeVar("T")

# 内置 UA 池：移动端用于 m.douban.com/rexxar，桌面端用于 movie.douban.com
MOBILE_UAS = [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/15.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 12; Pixel 5) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Mobile Safari/537.36",
]
DESKTOP_UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
]

REXXAR_REFERER = "https://m.douban.com/movie/"
WEB_REFERER = "https://movie.douban.com/"
# 日志脱敏：避免把 TMDB API Key 等凭据写入容器日志
_SENSITIVE_QUERY_RE = re.compile(r"([?&](?:api_key|apikey|token|key)=)[^&]+", re.I)


def _safe_url(url: str) -> str:
    """抹去 URL 查询串中的凭据，供日志输出使用。"""
    return _SENSITIVE_QUERY_RE.sub(r"\1***", str(url))


def is_image_bytes(data: Optional[bytes], min_bytes: int = 500) -> bool:
    """校验响应是真实图片（WebP/JPEG/PNG），拒绝 HTML 错误页/反爬页。"""
    return bool(image_mime(data, min_bytes=min_bytes))


def image_mime(data: Optional[bytes], min_bytes: int = 500) -> str:
    """按文件魔数返回图片 MIME；非图片返回空串。"""
    if not data or len(data) < min_bytes:
        return ""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return ""


class RateLimited(Exception):
    """被限流（403/429 或业务软封禁）。"""


class FetchError(Exception):
    """网络层失败（重试耗尽）。"""


class DoubanHTTP:
    """线程安全的豆瓣 HTTP 客户端，集中处理反爬。"""

    def __init__(self, cfg: Config, sleep: Optional[Callable[[float], None]] = None):
        net = cfg.section("network")
        self.timeout: int = int(net.get("timeout", 25))
        self.retries: int = int(net.get("retries", 3))
        self.delay: float = float(net.get("request_delay", 0.6))
        self.jitter: float = float(net.get("delay_jitter", 0.4))
        self.backoff: float = float(net.get("backoff_base", 2.0))
        self.circuit_threshold: int = int(net.get("circuit_threshold", 3))
        self.circuit_cooldown: float = float(net.get("circuit_cooldown", 60))
        custom_uas: List[str] = list(net.get("user_agents") or [])
        self.mobile_uas = custom_uas or MOBILE_UAS
        self.desktop_uas = custom_uas or DESKTOP_UAS
        self._sleep = sleep or time.sleep
        self._lock = threading.RLock()
        self._empty_streak = 0
        self._last_request = 0.0
        # 最近一次请求收到的 HTTP 状态码（供上层区分 400/404 永久失败与网络/限流失败）
        self.last_status: Optional[int] = None
        # 生产环境建议保留证书校验；关闭仅用于部分精简容器缺少 CA 证书的场景。
        self._ctx = ssl.create_default_context()
        if str(os.environ.get("MOVIEVAULT_INSECURE_SSL", "")).lower() in ("1", "true", "yes"):
            self._ctx.check_hostname = False
            self._ctx.verify_mode = ssl.CERT_NONE

    # ---------------------------- 基础请求 --------------------------------
    def _headers(self, kind: str) -> Dict[str, str]:
        if kind == "mobile":
            return {
                "User-Agent": random.choice(self.mobile_uas),
                "Referer": REXXAR_REFERER,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
        return {
            "User-Agent": random.choice(self.desktop_uas),
            "Referer": WEB_REFERER,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }

    def _pace(self) -> None:
        """全局节奏控制：保证相邻请求至少间隔 delay，并叠加抖动。"""
        with self._lock:
            gap = max(0.0, self.delay + random.uniform(0, self.jitter) - (time.time() - self._last_request))
            if gap > 0:
                self._sleep(gap)
            self._last_request = time.time()

    def _cooldown_if_needed(self) -> None:
        if self._empty_streak >= self.circuit_threshold:
            log_line("net", f"触发豆瓣熔断冷却 {self.circuit_cooldown:.0f}s（连续空/限流 {self._empty_streak} 次）")
            self._sleep(self.circuit_cooldown)
            self._empty_streak = 0

    def request_bytes(self, url: str, kind: str = "mobile",
                      extra_headers: Optional[Dict[str, str]] = None,
                      *, respect_circuit: bool = True) -> bytes:
        """带退避的原始字节请求；403/429 视为限流，持续失败抛 FetchError。

        一次请求内的多次重试只算一次熔断计数，避免单个 403 触发 60s 全局冷却；
        图片 CDN 下载不参与 API 熔断，防止详情接口被限流时拖累海报下载。
        """
        headers = self._headers(kind)
        if extra_headers:
            headers.update(extra_headers)
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries):
            self.last_status = None
            if respect_circuit:
                self._cooldown_if_needed()
            self._pace()
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                last_exc = exc
                self.last_status = exc.code
                if exc.code in (403, 429):
                    wait = self.backoff * (2 ** attempt) + random.uniform(0, self.jitter)
                    log_line("net", f"豆瓣限流 HTTP {exc.code}（第 {attempt + 1}/{self.retries} 次）: {_safe_url(url)}，退避 {wait:.1f}s")
                    self._sleep(wait)
                elif exc.code >= 500:
                    wait = self.backoff * (2 ** attempt)
                    log_line("net", f"豆瓣服务端 HTTP {exc.code}（第 {attempt + 1}/{self.retries} 次）: {_safe_url(url)}，退避 {wait:.1f}s")
                    self._sleep(wait)
                else:
                    log_line("net", f"豆瓣 HTTP {exc.code}: {_safe_url(url)}")
                    raise FetchError(f"HTTP {exc.code}: {_safe_url(url)}") from exc
            except Exception as exc:  # noqa: BLE001 - 超时/DNS/连接重置等
                last_exc = exc
                wait = self.backoff * (2 ** attempt) + random.uniform(0, self.jitter)
                log_line("net", f"豆瓣请求异常（第 {attempt + 1}/{self.retries} 次）: {_safe_url(url)} -> {exc!r}，退避 {wait:.1f}s")
                self._sleep(wait)
        if respect_circuit:
            self._empty_streak += 1
        raise FetchError(f"请求失败({self.retries}次): {_safe_url(url)} -> {last_exc!r}")

    def get_json(self, url: str, kind: str = "mobile") -> Optional[Any]:
        """请求 JSON。返回 None 表示网络失败（调用方不应落盘）。"""
        try:
            raw = self.request_bytes(url, kind)
            return json.loads(raw.decode("utf-8", "ignore"))
        except FetchError:
            return None

    # ---------------------------- 业务接口 --------------------------------
    def rexxar_search(self, query: str) -> Optional[List[Dict[str, Any]]]:
        """rexxar 搜索。返回 target 列表；空列表代表"无结果或软限流"。"""
        url = "https://m.douban.com/rexxar/api/v2/search?q=" + urllib.parse.quote(query) + "&type=movie"
        data = self.get_json(url, "mobile")
        if data is None:
            return None
        items = (data.get("subjects") or {}).get("items") or []
        targets = [it.get("target") for it in items if isinstance(it, dict) and it.get("target")]
        self._note_empty(not targets)
        return targets

    def abstract(self, subject_id: str) -> Optional[Dict[str, Any]]:
        """subject_abstract 详情（评分/类型/国家/导演）；随机参数规避缓存。"""
        url = (
            f"https://movie.douban.com/j/subject_abstract?subject_id={subject_id}"
            f"&_={random.randint(10 ** 10, 10 ** 11)}"
        )
        data = self.get_json(url, "desktop")
        if not data or data.get("r") != 0:
            return None
        sub = data.get("subject")
        self._note_empty(not sub)
        return sub

    def movie_detail(self, subject_id: str) -> Optional[Dict[str, Any]]:
        """rexxar v2 影片详情（含 pic / cover_url，用于补齐 subject_abstract 缺失的海报地址）。"""
        url = f"https://m.douban.com/rexxar/api/v2/movie/{subject_id}?for_mobile=1"
        data = self.get_json(url, "mobile")
        if not isinstance(data, dict) or not data.get("id"):
            return None
        return data

    def interests(self, user_id: str, status: str, start: int, count: int) -> Optional[Dict[str, Any]]:
        """用户观影记录分页。返回原始 dict 含 total/interests。"""
        url = (
            f"https://m.douban.com/rexxar/api/v2/user/{user_id}/interests"
            f"?type=movie&status={status}&start={start}&count={count}&ck=&for_mobile=1"
        )
        data = self.get_json(url, "mobile")
        if data is None:
            return None
        if "interests" not in data:
            self._note_empty(True)
            return None
        self._note_empty(not data.get("interests"))
        return data

    def tmdb_search_poster(self, title: str, year: Optional[int], api_key: str,
                           size: str = "w500") -> str:
        """可选兜底：用 TMDB 官方 API 按片名+年份查海报地址。

        需配置 network.tmdb_api_key；年份相差超过 1 年的候选直接丢弃，
        避免同名新版/翻拍版误配。
        """
        params = {"api_key": api_key, "query": title, "include_adult": "false"}
        if year:
            params["year"] = str(year)
        url = "https://api.themoviedb.org/3/search/movie?" + urllib.parse.urlencode(params)
        data = self.get_json(url, "desktop")
        if not isinstance(data, dict):
            return ""
        for item in (data.get("results") or []):
            if not isinstance(item, dict) or not item.get("poster_path"):
                continue
            try:
                ry = int(str(item.get("release_date") or "")[:4] or 0)
            except ValueError:
                ry = 0
            if year and ry and abs(ry - year) > 1:
                continue
            return f"https://image.tmdb.org/t/p/{size}/{str(item['poster_path']).lstrip('/')}"
        return ""

    def poster_bytes(self, url: str) -> Optional[bytes]:
        """下载海报；使用桌面 Referer（豆瓣图片防盗链），并校验图片魔数。

        豆瓣有时会把图片请求重定向到 HTML 页面（照片页/登录/风控页），
        若不校验内容类型，就会把几十 KB 的 HTML 误当成 .webp 落盘。
        """
        try:
            data = self.request_bytes(url, "desktop", respect_circuit=False)
        except FetchError:
            return None
        return data if is_image_bytes(data) else None

    def _note_empty(self, empty: bool) -> None:
        if empty:
            self._empty_streak += 1
        else:
            self._empty_streak = 0
