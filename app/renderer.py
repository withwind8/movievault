"""网页渲染：把 SQLite 视图数据注入 HTML 模板，生成单文件静态页。

模板为深色影院风格的卡片网格，支持多维筛选；此处只做数据注入与配置化
文案替换。海报使用本地 /posters/{sid}.webp（服务内直接 serve，离线可用）。
本地影片会附带可播放文件与同名字幕清单（仅序号/语言标签，不含服务器路径）。
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .config import Config
from .db import Store
from .media import list_subtitles, safe_local_path

# 前端真正使用的字段：summary/files/url/folder 等大字段或可推导字段不下发，
# 空值/False/0 一律省略（前端按默认值处理），大幅缩小主 HTML 体积。
FRONTEND_FIELDS = (
    "subject_id", "title", "original_title", "year", "rating", "rating_count",
    "genres", "countries", "languages", "directors", "actors", "duration",
    "cover", "query_cn", "query_en", "local", "watched", "wish", "wish_date",
    "wish_comment", "my_rating", "my_date", "comment", "folders", "file_mtime",
    "subtitles", "file_size", "playable", "media_type", "release_date", "summary",
)


def _slim(movie: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in FRONTEND_FIELDS:
        v = movie.get(key)
        if v is None or v == "" or v == [] or v is False or v == 0:
            continue
        out[key] = v
    # 手动补录影片（subject_id 非纯数字）可能需要外部资料链接；豆瓣链接由前端按 sid 推导
    url = str(movie.get("url") or "")
    if url.startswith("http") and "movie.douban.com/subject/" not in url:
        out["url"] = url
    return out


class Renderer:
    def __init__(self, cfg: Config, store: Store, poster_paths: Dict[str, str]):
        self.cfg = cfg
        self.store = store
        self.poster_paths = poster_paths
        tpl = cfg.section("storage")
        self.template_path = Path(
            os.environ.get("MOVIEVAULT_TEMPLATE")
            or str(Path(__file__).resolve().parent / "templates" / "index.html")
        )
        self.lib_paths = [str(p) for p in (cfg.section("library").get("paths", []) or [])]
        self.auth_enabled = bool(str(cfg.section("auth").get("password", "") or ""))
        # 默认输出到数据目录（持久化卷，可写）；可用 server.output_dir 覆盖。
        # 这样 Docker 中 /app 只读也不受影响，网页与数据同生命周期。
        out = cfg.section("server")
        out_dir = Path(str(out.get("output_dir", "") or "")).expanduser()
        if not str(out.get("output_dir", "") or "").strip():
            out_dir = Path(str(tpl.get("data_dir", "/data"))).expanduser()
        self.output_path = out_dir / "index.html"
        self.page_title = str(cfg.section("server").get("page_title", "私人电影库"))
        self.page_subtitle = str(cfg.section("server").get("page_subtitle", "") or "")
        if not self.page_subtitle:
            nick = str(cfg.section("douban").get("nickname", "") or "")
            tail = f"豆瓣「{nick}」观影记录" if nick else "豆瓣观影记录"
            self.page_subtitle = f"本地收藏 + {tail} · 浏览 · 筛选 · 发现你的下一部好电影"
        # 数据 JSON 短时缓存：前端轮询版本时避免每次全量扫描海报目录与字幕目录；
        # 同步结束会调用 render() 立即刷新缓存，保证变更及时可见。
        self._data_lock = threading.Lock()
        self._data_cache: Optional[Tuple[float, str, str, int]] = None
        self._data_ttl = 2.0

    @staticmethod
    def _etag(data: str) -> str:
        return '"' + hashlib.blake2b(data.encode("utf-8"), digest_size=10).hexdigest() + '"'

    def _build_data(self) -> Tuple[str, str, int]:
        rows = self.movies()
        data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        return data, self._etag(data), len(rows)

    def _cached_data(self, *, force: bool = False) -> Tuple[str, str, int]:
        now = time.monotonic()
        with self._data_lock:
            cache = self._data_cache
            if cache is not None and not force and now - cache[0] < self._data_ttl:
                return cache[1], cache[2], cache[3]
        built = self._build_data()
        with self._data_lock:
            self._data_cache = (time.monotonic(), *built)
        return built

    def movies(self) -> List[Dict[str, Any]]:
        """生成前端电影数据；海报 URL 指向本地文件，并附带字幕清单。"""
        rows = self.store.build_movies_view()
        dir_cache: Dict[str, List[str]] = {}
        # 海报可能在 Renderer 初始化之后才由同步补齐，实时扫描海报目录，
        # 保证「拿到海报后第一时间」在数据与页面中反映，无需重启服务。
        storage = self.cfg.section("storage")
        poster_dir = Path(str(storage.get("poster_dir", "") or ""))
        prefix = str(storage.get("poster_url_prefix", "/posters/"))
        # 海报 URL 带 mtime_ns 版本：文件被重下/替换时 URL 立即变化，
        # 浏览器可放心对版本化 URL 做 immutable 长缓存而不会滞后。
        live_posters: Dict[str, str] = {}
        if poster_dir.is_dir():
            with os.scandir(poster_dir) as entries:
                for e in entries:
                    if not e.name.endswith(".webp") or not e.is_file():
                        continue
                    try:
                        st = e.stat()
                    except OSError:
                        continue
                    if st.st_size <= 0:
                        continue
                    live_posters[e.name[:-5]] = f"{prefix}{e.name}?v={st.st_mtime_ns}"
        for m in rows:
            sid = m.get("subject_id", "")
            if sid in live_posters:
                m["cover"] = live_posters[sid]
            elif sid in self.poster_paths:
                m["cover"] = self.poster_paths[sid]
            elif m.get("cover", "").startswith("http"):
                # 未下载的海报不用远程地址（豆瓣防盗链），置空走占位
                m["cover"] = ""
            # 本地影片：定位可播放文件并扫描同名字幕（缓存目录列举，避免重复 IO）
            video_path = None
            for rel in (m.get("files") or []):
                video_path = safe_local_path(self.lib_paths, rel)
                if video_path is not None:
                    break
            m["playable"] = video_path is not None
            # 精确文件大小直接交给前端内置解码器，避免加载时发 HEAD 探测（易被浏览器磁盘缓存锁阻塞）
            try:
                m["file_size"] = video_path.stat().st_size if video_path is not None else 0
            except OSError:
                m["file_size"] = 0
            m["subtitles"] = list_subtitles(video_path, dir_cache) if video_path else []
        # 默认按评分、年份排序
        rows.sort(key=lambda m: (-(m.get("rating") or 0), -(m.get("year") or 0), m.get("title") or ""))
        return [_slim(m) for m in rows]

    def render(self) -> Path:
        payload, etag, _ = self._cached_data(force=True)
        tpl = self.template_path.read_text(encoding="utf-8")
        out = tpl.replace("__MOVIES_JSON__", payload)
        out = out.replace("__PAGE_TITLE__", html.escape(self.page_title))
        out = out.replace("__PAGE_SUBTITLE__", html.escape(self.page_subtitle))
        out = out.replace("__AUTH_ENABLED__", "1" if self.auth_enabled else "0")
        out = out.replace("__APP_VERSION__", json.dumps(__version__))
        out = out.replace("__DATA_VERSION__", json.dumps(etag))
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        # 原子替换：Web 线程随时可能读取 index.html，避免读到半写入内容
        tmp = self.output_path.with_name(self.output_path.name + ".tmp")
        tmp.write_text(out, encoding="utf-8")
        os.replace(tmp, self.output_path)
        return self.output_path

    def data_json(self) -> str:
        """供 /api/movies 使用的 JSON 字符串。"""
        return self._cached_data()[0]

    def data_version(self) -> Dict[str, Any]:
        """轻量数据版本：供前端轮询判断是否需要重新拉取完整列表。"""
        _, etag, count = self._cached_data()
        return {"etag": etag, "count": count}


class LazyRenderer:
    """延迟构建 Renderer，供依赖注入使用；海报路径变化时可刷新。"""

    def __init__(self, cfg: Config, store: Store, poster_paths: Dict[str, str]):
        self._cfg = cfg
        self._store = store
        self._poster_paths = poster_paths
        self._impl: Optional[Renderer] = None

    def _get(self) -> Renderer:
        if self._impl is None:
            self._impl = Renderer(self._cfg, self._store, self._poster_paths)
        return self._impl

    def refresh(self, poster_paths: Optional[Dict[str, str]] = None) -> None:
        """重建渲染器并刷新海报路径映射。"""
        if poster_paths is not None:
            self._poster_paths = poster_paths
        self._impl = None

    def render(self) -> Path:
        return self._get().render()

    def data_json(self) -> str:
        return self._get().data_json()

    def data_version(self) -> Dict[str, Any]:
        return self._get().data_version()

    @property
    def output_path(self) -> Path:
        return self._get().output_path
