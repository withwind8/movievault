"""网页渲染：把 SQLite 视图数据注入 HTML 模板，生成单文件静态页。

模板来自旧项目（深色影院风格、卡片网格、多维筛选），此处仅做数据注入与
配置化文案替换。海报使用本地 /posters/{sid}.webp（服务内直接 serve，离线可用）。
"""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
from typing import Any, Dict, List

from .config import Config
from .db import Store


class Renderer:
    def __init__(self, cfg: Config, store: Store, poster_paths: Dict[str, str]):
        self.cfg = cfg
        self.store = store
        self.poster_paths = poster_paths
        tpl = cfg.section("storage")
        self.template_path = Path(
            os.environ.get("MOVIEVAULT_TEMPLATE", "app/templates/index.html")
        )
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

    def movies(self) -> List[Dict[str, Any]]:
        """生成前端电影数据；海报 URL 指向本地文件。"""
        rows = self.store.build_movies_view()
        for m in rows:
            sid = m.get("subject_id", "")
            if sid in self.poster_paths:
                m["cover"] = self.poster_paths[sid]
            elif m.get("cover", "").startswith("http"):
                # 未下载的海报不用远程地址（豆瓣防盗链），置空走占位
                m["cover"] = ""
        # 默认按评分、年份排序
        rows.sort(key=lambda m: (-(m.get("rating") or 0), -(m.get("year") or 0), m.get("title") or ""))
        return rows

    def render(self) -> Path:
        data = self.movies()
        tpl = self.template_path.read_text(encoding="utf-8")
        payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
        out = tpl.replace("__MOVIES_JSON__", payload)
        out = out.replace("__PAGE_TITLE__", html.escape(self.page_title))
        out = out.replace("__PAGE_SUBTITLE__", html.escape(self.page_subtitle))
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_path.write_text(out, encoding="utf-8")
        return self.output_path

    def data_json(self) -> str:
        """供 /api/movies 使用的 JSON 字符串。"""
        return json.dumps(self.movies(), ensure_ascii=False)
