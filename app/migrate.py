"""从旧版散落 JSON 数据迁移到 SQLite。

旧项目数据在 <电影库>/.movie_site/ 下：parsed.json / all_ids.json / details.jsonl /
watched.json / posters/。迁移器把它们导入 SQLite，避免重复抓取 1600+ 条记录与海报。

迁移是无损的：直接拷贝海报文件、按 file 对齐重建 local_files 与 movies。
同 subject_id 冲突时以 details（更完整的元数据）为准，watched 独立表不受影响。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .db import Store
from .models import LocalFile, Movie, WatchedRecord
from .scanner import normalize_rel


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def migrate(site_dir: str | os.PathLike, store: Store, poster_dir: str | os.PathLike,
            *, copy_posters: bool = True) -> Dict[str, int]:
    """执行迁移，返回各部分计数。"""
    site = Path(site_dir).expanduser()
    poster_dir = Path(poster_dir).expanduser()
    poster_dir.mkdir(parents=True, exist_ok=True)
    stats: Dict[str, int] = {"local_files": 0, "movies": 0, "watched": 0, "posters": 0}

    parsed = json.loads((site / "parsed.json").read_text(encoding="utf-8")) if (site / "parsed.json").exists() else []
    ids = json.loads((site / "all_ids.json").read_text(encoding="utf-8")) if (site / "all_ids.json").exists() else []
    details = _load_jsonl(site / "details.jsonl")
    watched = json.loads((site / "watched.json").read_text(encoding="utf-8")) if (site / "watched.json").exists() else []

    # 以 parsed 的文件顺序为准，用 file 作主键对齐（避免旧的 i 索引串位问题）
    id_by_file = {normalize_rel(x.get("file", "")): x for x in ids}
    det_by_file = {normalize_rel(x.get("file", "")): x for x in details}

    movies: Dict[str, Movie] = {}
    for p in parsed:
        f = normalize_rel(p.get("file", ""))
        aid = id_by_file.get(f, {})
        det = det_by_file.get(f, {})
        sid = str(det.get("id") or aid.get("id") or "")
        # 本地文件记录（无论是否匹配到 sid 都保留，保证文件增删检测完整）
        lf = LocalFile(
            path=f, subject_id=sid, folder=str(p.get("folder", "")),
            parsed_cn=str(p.get("cn", "")), parsed_en=str(p.get("en", "")),
            parsed_year=p.get("year"), display_cn=str(p.get("display_cn", "")),
        )
        store.upsert_local_file(lf)
        stats["local_files"] += 1

        if sid:
            m = Movie(
                subject_id=sid,
                title=str(det.get("title") or aid.get("title") or p.get("cn") or p.get("en") or ""),
                original_title=str(det.get("original_title") or aid.get("sub_title") or ""),
                year=det.get("year") or (int(p["year"]) if p.get("year") else None),
                rating=det.get("rating"),
                rating_count=det.get("rating_count"),
                genres=list(det.get("genres") or []),
                countries=list(det.get("countries") or []),
                languages=list(det.get("languages") or []),
                directors=list(det.get("directors") or []),
                actors=list(det.get("actors") or []),
                cover_url=str(det.get("cover") or aid.get("img") or ""),
                url=str(det.get("url") or f"https://movie.douban.com/subject/{sid}/"),
                duration=str(det.get("duration") or ""),
                summary=str(det.get("summary") or ""),
                source="local",
            )
            movies[sid] = m

    # 已看记录（含其自带电影元数据）
    for w in watched:
        sid = str(w.get("id") or "")
        if not sid:
            continue
        rec = WatchedRecord(
            subject_id=sid, title=str(w.get("title") or ""),
            my_rating=w.get("my_rating"), my_date=str(w.get("my_date") or ""),
            comment=str(w.get("comment") or ""), tags=list(w.get("tags") or []),
        )
        store.upsert_watched(rec)
        stats["watched"] += 1
        if sid not in movies:
            movies[sid] = Movie(
                subject_id=sid, title=str(w.get("title") or ""),
                year=w.get("year"), rating=w.get("rating"), rating_count=w.get("rating_count"),
                genres=list(w.get("genres") or []), countries=list(w.get("countries") or []),
                languages=list(w.get("languages") or []), directors=list(w.get("directors") or []),
                actors=list(w.get("actors") or []), cover_url=str(w.get("cover") or ""),
                url=str(w.get("url") or f"https://movie.douban.com/subject/{sid}/"),
                source="douban",
            )

    store.upsert_movies(movies.values())
    stats["movies"] = len(movies)

    # 海报：优先拷贝旧 posters/ 下的 {sid}.webp
    src_posters = site.parent / "posters"
    if copy_posters and src_posters.exists():
        for fp in src_posters.glob("*.webp"):
            dst = poster_dir / fp.name
            if not dst.exists():
                shutil.copy2(fp, dst)
                stats["posters"] += 1

    # 迁移旧状态：下一步同步会基于这些指纹做真正的增量
    state_file = site / "state.json"
    if state_file.exists():
        try:
            old = json.loads(state_file.read_text(encoding="utf-8"))
            store.set_states({
                "watched_total": old.get("watched_total", ""),
                "watched_fp": old.get("watched_fp", ""),
                "rating_last_time": old.get("rating_last_time", ""),
            })
        except ValueError:
            pass
    return stats
