"""豆瓣数据服务：已看记录增量同步、本地影片元数据补全、评分刷新、海报下载。

增量策略（网络请求最少）：
- 已看记录：拉第 0 页比对 (total, 顶部指纹)。无变化 -> 0 请求；有变化 -> 从 start=0
  逐页拉取，遇到"整页都在库且指纹一致"即停止（因记录按时间倒序，旧记录不会变）。
- 评分：已看电影的评分随记录更新；本地独占电影每 rating_refresh_days 天全量刷一次。
- 本地新增文件：优先 id_overrides，否则 rexxar 搜索 + 年份打分匹配，再取 abstract 详情。

返回结构化 SyncReport，供调度器/API/日志统一使用。
"""
from __future__ import annotations

import hashlib
import json
import copy
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import Config
from .db import Store, now_str
from .http_client import DoubanHTTP, is_image_bytes
from .matcher import (
    _cover_url_of, infer_languages, initial_release_fields, is_late_release,
    manual_entry_for_path, norm_regions, normalize_media_type, normalize_poster_url,
    override_sid, parse_abstract, parse_release_date, photo_page_image_url, pick_best,
    poster_download_url,
)
from .logutil import log as log_line
from .models import LocalFile, Movie, WatchedRecord, WishRecord
from .scanner import ParsedName, parse_filename


@dataclass
class SyncReport:
    """一次同步的结果摘要。"""
    started_at: str = ""
    finished_at: str = ""
    local_added: List[str] = field(default_factory=list)
    local_removed: List[str] = field(default_factory=list)
    local_matched: List[str] = field(default_factory=list)
    local_rematched: List[str] = field(default_factory=list)
    watched_changed: bool = False
    watched_count: int = 0
    watched_added: int = 0
    watched_updated: int = 0
    watched_removed: int = 0
    watched_added_titles: List[str] = field(default_factory=list)
    watched_updated_titles: List[str] = field(default_factory=list)
    watched_removed_titles: List[str] = field(default_factory=list)
    wish_changed: bool = False
    wish_count: int = 0
    wish_added: int = 0
    wish_updated: int = 0
    wish_removed: int = 0
    wish_added_titles: List[str] = field(default_factory=list)
    wish_updated_titles: List[str] = field(default_factory=list)
    wish_removed_titles: List[str] = field(default_factory=list)
    ratings_refreshed: int = 0
    ratings_changed: int = 0
    rating_changes: List[str] = field(default_factory=list)
    metadata_refreshed: int = 0
    release_dates_checked: int = 0
    release_dates_fixed: int = 0
    posters_downloaded: int = 0
    posters_resolved: int = 0
    poster_errors: List[str] = field(default_factory=list)
    orphans_removed: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    stages: Dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        """返回与内部状态隔离的快照，供 API/日志消费。"""
        return copy.deepcopy(self.__dict__)


def top_fingerprint(interests: List[Dict[str, Any]]) -> str:
    """第 0 页指纹：subject_id + 我的星级 + 短评，检测增删改。"""
    fp = [
        (str((it.get("subject") or {}).get("id") or ""),
         (it.get("rating") or {}).get("star_count"),
         (it.get("comment") or "").strip())
        for it in interests
    ]
    return hashlib.md5(json.dumps(fp, ensure_ascii=False).encode("utf-8")).hexdigest()


def wish_top_fingerprint(interests: List[Dict[str, Any]]) -> str:
    """想看第 0 页指纹：subject_id + 收藏时间 + 备注，检测增删改。"""
    fp = [
        (str((it.get("subject") or {}).get("id") or ""),
         str(it.get("create_time") or ""),
         (it.get("comment") or "").strip())
        for it in interests
    ]
    return hashlib.md5(json.dumps(fp, ensure_ascii=False).encode("utf-8")).hexdigest()


def normalize_timestamp(value: Any) -> str:
    """豆瓣记录时间统一为 ``YYYY-MM-DD HH:MM:SS``（兼容只有日期的旧数据）。"""
    text = str(value or "").strip().replace("T", " ")
    if len(text) >= 19 and text[4:5] == "-" and text[7:8] == "-":
        return text[:19]
    return text[:10]


def parse_interest(it: Dict[str, Any]) -> Optional[WatchedRecord]:
    """把 rexxar interest 条目转成 WatchedRecord。"""
    s = it.get("subject") or {}
    sid = str(s.get("id") or "")
    if not sid:
        return None
    mine = it.get("rating") or {}
    star = mine.get("star_count")
    try:
        star = int(star) if star is not None else None
    except (ValueError, TypeError):
        star = None
    return WatchedRecord(
        subject_id=sid,
        title=s.get("title") or "",
        my_rating=star,
        my_date=normalize_timestamp(it.get("create_time")),
        comment=(it.get("comment") or "").strip(),
        tags=list(it.get("tags") or []),
        updated_at=now_str(),
    )


def parse_wish(it: Dict[str, Any], *, sync_my_rating: bool = True) -> Optional[WishRecord]:
    """把 rexxar interest（status=mark，即豆瓣「想看」）条目转成 WishRecord。"""
    s = it.get("subject") or {}
    sid = str(s.get("id") or "")
    if not sid:
        return None
    wish_date = normalize_timestamp(it.get("create_time"))
    comment = (it.get("comment") or "").strip()
    tags = list(it.get("tags") or [])
    if not sync_my_rating:
        wish_date, comment, tags = "", "", []
    return WishRecord(
        subject_id=sid,
        title=s.get("title") or "",
        wish_date=wish_date,
        comment=comment,
        tags=tags,
        updated_at=now_str(),
    )


def interest_to_movie(it: Dict[str, Any], *, sync_my_rating: bool = True) -> Optional[Movie]:
    """从 interest 条目提取电影元数据（评分随记录自带，省去额外请求）。"""
    s = it.get("subject") or {}
    sid = str(s.get("id") or "")
    if not sid:
        return None
    r = s.get("rating") or {}
    try:
        year = int(str(s.get("year") or "")[:4]) or None
    except (ValueError, TypeError):
        year = None
    parts = [p.strip() for p in (s.get("card_subtitle") or "").split(" / ")]
    countries = norm_regions(parts[1]) if len(parts) > 1 else []
    pic = (s.get("pic") or {}).get("normal") or ""
    try:
        rating = float(r.get("value")) if r.get("value") else None
    except (ValueError, TypeError):
        rating = None
    pubdate = parse_release_date(s.get("pubdate"))
    release_date, release_checked = initial_release_fields(pubdate, year)
    return Movie(
        subject_id=sid,
        title=s.get("title") or "",
        original_title=s.get("original_title") or "",
        year=year, rating=rating,
        rating_count=r.get("count"),
        genres=list(s.get("genres") or [])[:6],
        countries=countries,
        languages=infer_languages(countries),
        directors=[x.get("name") for x in (s.get("directors") or []) if isinstance(x, dict) and x.get("name")][:5],
        actors=[x.get("name") for x in (s.get("actors") or []) if isinstance(x, dict) and x.get("name")][:5],
        cover_url=pic,
        url=s.get("url") or f"https://movie.douban.com/subject/{sid}/",
        media_type=normalize_media_type(s.get("subtype"), s.get("is_tv")),
        pubdate=pubdate,
        release_date=release_date,
        release_checked=release_checked,
        meta_checked=True,
        source="douban", updated_at=now_str(),
    )


class DoubanService:
    """编排豆瓣相关同步。"""

    def __init__(self, cfg: Config, store: Store, http: DoubanHTTP, *,
                 release_lookup: Any = None):
        self.cfg = cfg
        self.store = store
        self.http = http
        # 可选的最早上映日期外部校正器（Wikidata）；测试/离线场景可不传
        self.release_lookup = release_lookup
        db = cfg.section("douban")
        self.enabled: bool = bool(db.get("enabled", True))
        self.user_id = str(db.get("user_id", ""))
        self.status = str(db.get("status", "done"))
        self.page_size = int(db.get("page_size", 50))
        self.sync_my_rating = bool(db.get("sync_my_rating", True))
        self.overrides: Dict[str, str] = {str(k): str(v) for k, v in (db.get("id_overrides") or {}).items()}
        self.manual_entries: Dict[str, Dict[str, Any]] = {
            str(k): v for k, v in (db.get("manual_entries") or {}).items()
            if isinstance(v, dict) and v.get("subject_id")
        }
        self.poster_overrides: Dict[str, str] = {
            str(k): str(v) for k, v in (db.get("poster_overrides") or {}).items()
        }
        net = cfg.section("network")
        self.poster_workers = int(net.get("poster_workers", 4))
        self.tmdb_api_key = str(net.get("tmdb_api_key", "") or "").strip()
        self.tmdb_poster_size = str(net.get("tmdb_poster_size", "w500") or "w500")
        st = cfg.section("storage")
        self.poster_dir = Path(str(st.get("poster_dir", "/data/posters"))).expanduser()
        self.poster_dir.mkdir(parents=True, exist_ok=True)
        # 豆瓣详情持续 403 的条目短期内不再重复请求，避免每次同步触发多轮退避导致耗时数十秒
        self._detail_failures: Dict[str, float] = {}

    # ---------------------------- 已看记录 --------------------------------
    def sync_watched(self, report: SyncReport, *, force: bool = False) -> None:
        """增量同步已看记录。

        force=True 时强制全量分页重拉（不按旧指纹提前停止），用于时间精度/
        上映日期迁移和手动强制刷新，确保旧记录也能回填最新字段。
        """
        if not self.enabled:
            return
        d0 = self.http.interests(self.user_id, self.status, 0, self.page_size)
        if d0 is None:
            report.errors.append("无法获取已看记录第0页（网络/限流）")
            return
        total = int(d0.get("total") or 0)
        fp = top_fingerprint(d0.get("interests") or [])
        stored_total = int(self.store.get_state("watched_total", "-1"))
        stored_fp = self.store.get_state("watched_fp", "")
        if not force and total == stored_total and fp == stored_fp:
            return  # 零变化，0 额外请求
        report.watched_changed = True

        old_map = self.store.watched_fingerprints()
        cached: List[Dict[str, Any]] = []
        start, guard = 0, total // max(self.page_size, 1) + 3
        page = d0
        while page and start < max(total, 1) and guard > 0:
            interests = page.get("interests") or []
            if not interests:
                break
            cached.extend(interests)
            # 判断整页是否"已知且指纹一致"（旧记录不会变，可提前停止）
            all_known = True
            for it in interests:
                rec = parse_interest(it)
                if not rec:
                    continue
                if rec.subject_id not in old_map or rec.fingerprint()[1:] != old_map[rec.subject_id]:
                    all_known = False
                    break
            if all_known and start > 0 and not force:
                break
            start += self.page_size
            guard -= 1
            if start >= total:
                break
            page = self.http.interests(self.user_id, self.status, start, self.page_size)

        # 聚合并去重（按 sid，后出现的覆盖前面的）
        records: Dict[str, WatchedRecord] = {}
        movies: Dict[str, Movie] = {}
        for it in cached:
            rec = parse_interest(it)
            if rec:
                if not self.sync_my_rating:
                    rec.my_rating, rec.my_date, rec.comment = None, "", ""
                records[rec.subject_id] = rec
            mov = interest_to_movie(it, sync_my_rating=self.sync_my_rating)
            if mov:
                movies[mov.subject_id] = mov

        new_sids = set(records) - set(old_map)
        gone_sids = set(old_map) - set(records)
        updated_sids = {
            sid for sid in set(records) & set(old_map)
            if records[sid].fingerprint()[1:] != old_map[sid]
        }

        # 抓取完整性守卫：分页过程中若遇限流/网络中断，可能只抓到前几页。
        # 此时绝不能把"没抓到"误判为"用户删除了"，否则会清空大量已看记录。
        # 只有实际抓到的记录数达到 total 的 90% 以上，才允许执行删除。
        coverage = (len(records) / total) if total > 0 else 1.0
        complete = coverage >= 0.9
        if not complete:
            extra = (f"为保护数据本次未删除 {len(gone_sids)} 条缺失记录"
                     if gone_sids else "本次不更新同步状态")
            report.errors.append(
                f"已看记录仅抓取 {len(records)}/{total}（{coverage:.0%}），{extra}"
            )
            gone_sids = set()

        def _title_of(sid: str) -> str:
            if sid in records and records[sid].title:
                return records[sid].title
            mov = self.store.get_movie(sid)
            return (mov.title if mov and mov.title else sid)

        self.store.upsert_watched_many(records.values())
        self.store.upsert_movies(movies.values())
        if gone_sids:
            self.store.delete_watched(gone_sids)
        if complete:
            # 抓取不完整时不落库完成状态，避免下次同步误判「无变化」而不再重试
            self.store.set_states({
                "watched_total": total,
                "watched_fp": fp,
                "watched_count": len(records),
                "watched_last_sync": now_str(),
            })
        report.watched_count = len(records)
        report.watched_added = len(new_sids)
        report.watched_updated = len(updated_sids)
        report.watched_removed = len(gone_sids)
        report.watched_added_titles = sorted(_title_of(s) for s in new_sids)
        report.watched_updated_titles = sorted(
            records[s].title or _title_of(s) for s in updated_sids
        )
        report.watched_removed_titles = sorted(_title_of(s) for s in gone_sids)

    # ---------------------------- 想看记录 --------------------------------
    def sync_wish(self, report: SyncReport, *, force: bool = False) -> None:
        """增量同步豆瓣「想看」记录（rexxar status=mark）；force=True 全量分页重拉。"""
        if not self.enabled:
            return
        d0 = self.http.interests(self.user_id, "mark", 0, self.page_size)
        if d0 is None:
            report.errors.append("无法获取想看记录第0页（网络/限流）")
            return
        total = int(d0.get("total") or 0)
        fp = wish_top_fingerprint(d0.get("interests") or [])
        stored_total = int(self.store.get_state("wish_total", "-1"))
        stored_fp = self.store.get_state("wish_fp", "")
        if not force and total == stored_total and fp == stored_fp:
            return  # 零变化，0 额外请求
        report.wish_changed = True

        old_map = self.store.wish_fingerprints()
        cached: List[Dict[str, Any]] = []
        start, guard = 0, total // max(self.page_size, 1) + 3
        page = d0
        while page and start < max(total, 1) and guard > 0:
            interests = page.get("interests") or []
            if not interests:
                break
            cached.extend(interests)
            all_known = True
            for it in interests:
                rec = parse_wish(it, sync_my_rating=self.sync_my_rating)
                if not rec:
                    continue
                if rec.subject_id not in old_map or rec.fingerprint()[1:] != old_map[rec.subject_id]:
                    all_known = False
                    break
            if all_known and start > 0 and not force:
                break
            start += self.page_size
            guard -= 1
            if start >= total:
                break
            page = self.http.interests(self.user_id, "mark", start, self.page_size)

        records: Dict[str, WishRecord] = {}
        movies: Dict[str, Movie] = {}
        for it in cached:
            rec = parse_wish(it, sync_my_rating=self.sync_my_rating)
            if rec:
                records[rec.subject_id] = rec
            mov = interest_to_movie(it, sync_my_rating=self.sync_my_rating)
            if mov:
                movies[mov.subject_id] = mov

        new_sids = set(records) - set(old_map)
        gone_sids = set(old_map) - set(records)
        updated_sids = {
            sid for sid in set(records) & set(old_map)
            if records[sid].fingerprint()[1:] != old_map[sid]
        }

        coverage = (len(records) / total) if total > 0 else 1.0
        complete = coverage >= 0.9
        if not complete:
            extra = (f"为保护数据本次未删除 {len(gone_sids)} 条缺失记录"
                     if gone_sids else "本次不更新同步状态")
            report.errors.append(
                f"想看记录仅抓取 {len(records)}/{total}（{coverage:.0%}），{extra}"
            )
            gone_sids = set()

        def _title_of(sid: str) -> str:
            if sid in records and records[sid].title:
                return records[sid].title
            mov = self.store.get_movie(sid)
            return (mov.title if mov and mov.title else sid)

        self.store.upsert_wishes(records.values())
        self.store.upsert_movies(movies.values())
        if gone_sids:
            self.store.delete_wishes(gone_sids)
        if complete:
            self.store.set_states({
                "wish_total": total,
                "wish_fp": fp,
                "wish_count": len(records),
                "wish_last_sync": now_str(),
            })
        report.wish_count = len(records)
        report.wish_added = len(new_sids)
        report.wish_updated = len(updated_sids)
        report.wish_removed = len(gone_sids)
        report.wish_added_titles = sorted(_title_of(s) for s in new_sids)
        report.wish_updated_titles = sorted(
            records[s].title or _title_of(s) for s in updated_sids
        )
        report.wish_removed_titles = sorted(_title_of(s) for s in gone_sids)

    # ---------------------------- 本地影片 --------------------------------
    def _apply_detail(self, sid: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """用 rexxar 详情补海报地址与影片元数据（类型/上映日期等）。"""
        detail = self.http.movie_detail(sid)
        if not detail:
            return None
        url = _cover_url_of(detail)
        if url:
            data["cover_url"] = url
        media_type = normalize_media_type(detail.get("subtype"), detail.get("is_tv"))
        if media_type:
            data["media_type"] = media_type
        pubdate = parse_release_date(
            detail.get("pubdate") or detail.get("pubdates") or detail.get("release_date")
        )
        if pubdate:
            data["pubdate"] = pubdate
            release_date, release_checked = initial_release_fields(pubdate, data.get("year"))
            data["release_date"] = release_date
            data["release_checked"] = release_checked
        data["meta_checked"] = True
        return detail

    def _manual_movie(self, sid: str, entry: Dict[str, Any], *, filename: str = "",
                      display: str = "") -> Dict[str, Any]:
        """把配置里的手动权威条目转为 Movie 字段（完全离线，不依赖豆瓣）。"""
        raw_countries = entry.get("countries") or []
        countries = norm_regions(" ".join(raw_countries) if isinstance(raw_countries, list) else str(raw_countries))
        langs = entry.get("languages") or infer_languages(countries, filename)
        if isinstance(langs, str):
            langs = [langs]
        poster = str(entry.get("poster_url") or "") or self.poster_overrides.get(sid, "")
        try:
            year = int(entry["year"]) if entry.get("year") else None
        except (ValueError, TypeError):
            year = None
        try:
            rating = float(entry["rating"]) if entry.get("rating") not in (None, "") else None
        except (ValueError, TypeError):
            rating = None
        manual_date = parse_release_date(
            entry.get("release_date") or entry.get("pubdate")
        )
        return {
            "subject_id": sid,
            "title": str(entry.get("title") or display or filename),
            "original_title": str(entry.get("original_title") or ""),
            "year": year,
            "rating": rating,
            "rating_count": entry.get("rating_count"),
            "genres": list(entry.get("genres") or [])[:6],
            "countries": countries,
            "languages": list(langs)[:3],
            "directors": list(entry.get("directors") or [])[:5],
            "actors": list(entry.get("actors") or [])[:5],
            "cover_url": poster,
            "url": str(entry.get("url") or ""),
            "duration": str(entry.get("duration") or ""),
            "summary": str(entry.get("summary") or ""),
            "media_type": normalize_media_type(
                entry.get("media_type") or entry.get("subtype") or entry.get("type"),
                entry.get("is_tv"),
            ) or "movie",
            "pubdate": "",
            "release_date": manual_date,
            "release_checked": manual_date,
            "meta_checked": True,
            "source": "manual",
            "updated_at": now_str(),
        }

    def _authoritative_sid(self, path: str) -> Optional[str]:
        """手动条目优先，其次 id_overrides；二者存在明确覆盖关系时不走自动搜索。"""
        entry = manual_entry_for_path(path, self.manual_entries)
        if entry:
            return str(entry["subject_id"])
        return override_sid(path, self.overrides)

    def match_local(self, lf: LocalFile, report: SyncReport) -> None:
        """为单个本地文件匹配 subject_id 并补全详情。"""
        fname = os.path.basename(lf.path)
        parsed = parse_filename(lf.path)
        # 1) 手动权威条目（适用于豆瓣未收录/搜索错配且无法用豆瓣 ID 表示的影片）
        entry = manual_entry_for_path(lf.path, self.manual_entries)
        if entry:
            sid = str(entry["subject_id"])
            lf.subject_id = sid
            data = self._manual_movie(sid, entry, filename=fname, display=parsed.display_cn)
            self.store.upsert_movie(Movie(**data))
            report.local_matched.append(lf.path)
            return
        # 2) 权威 ID 覆盖（最高豆瓣优先级，杜绝搜索错配；即使详情请求失败也绝不回退搜索）
        sid = override_sid(lf.path, self.overrides)
        if sid:
            sub = self.http.abstract(sid)
            lf.subject_id = sid
            if sub:
                data = parse_abstract(sid, sub, filename=fname, title_hint=parsed.display_cn, source="manual")
                data["title"] = data["title"] or lf.display_cn
                self._apply_detail(sid, data)
                self.store.upsert_movie(Movie(**data))
                report.local_matched.append(lf.path)
            else:
                report.errors.append(f"权威ID详情抓取失败: {lf.path} (id={sid})")
            return
        # 3) 搜索候选 + 严格校验与年份打分
        queries = [q for q in (parsed.cn, (parsed.en + " " + str(parsed.year)) if parsed.en and parsed.year else parsed.en) if q]
        best: Optional[Dict[str, Any]] = None
        for q in queries:
            targets = self.http.rexxar_search(q)
            if not targets:
                continue
            cand = pick_best(targets, parsed)
            if cand and cand.get("id"):
                best = cand
                break
        if not best:
            report.errors.append(f"未匹配: {lf.path}")
            return
        cand_id = str(best["id"])
        sub = self.http.abstract(cand_id)
        if sub:
            data = parse_abstract(cand_id, sub, filename=fname, title_hint=parsed.display_cn)
            data["title"] = data["title"] or lf.display_cn
            self._apply_detail(cand_id, data)
            self.store.upsert_movie(Movie(**data))
            lf.subject_id = cand_id
            report.local_matched.append(lf.path)
        else:
            report.errors.append(f"详情抓取失败: {lf.path} (id={cand_id})")

    def reconcile_overrides(self, report: SyncReport) -> None:
        """纠正已登记本地文件的权威 ID 错配（新增/修改覆盖或手动条目后立即生效）。"""
        if not (self.overrides or self.manual_entries):
            return
        for lf in self.store.all_local_files():
            want = self._authoritative_sid(lf.path)
            if not want or lf.subject_id == want:
                continue
            old = lf.subject_id or "未匹配"
            lf.subject_id = ""
            self.match_local(lf, report)
            if lf.subject_id == want:
                self.store.upsert_local_file(lf)
                report.local_rematched.append(f"{os.path.basename(lf.path)}: {old}→{want}")

    # ---------------------------- 评分刷新 --------------------------------
    def refresh_ratings(self, report: SyncReport, *, force: bool = False) -> None:
        """刷新本地影片的豆瓣评分（已看电影评分随记录更新，此处只处理本地独占片）。"""
        if not self.enabled:
            return
        import datetime
        days = int(self.cfg.section("scheduler").get("rating_refresh_days", 7))
        last = self.store.get_state("rating_last_time", "")
        due = force or not last
        if not due:
            try:
                due = (datetime.datetime.now() - datetime.datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).days >= days
            except ValueError:
                due = True
        local_sids = self.store.local_sids()
        watched_sids = self.store.all_watched_sids()
        manual_sids = {str(v["subject_id"]) for v in self.manual_entries.values()}
        todo = [sid for sid in local_sids
                if sid not in watched_sids and sid.isdigit() and sid not in manual_sids]
        if not todo:
            if due:
                self.store.set_state("rating_last_time", now_str())
            return
        if not due:
            # 未到全量周期：只刷无评分的
            todo = [sid for sid in todo if not (self.store.get_movie(sid) or Movie(sid)).rating]
        if not todo:
            return
        changed = 0
        for sid in todo:
            sub = self.http.abstract(sid)
            if sub and sub.get("rate"):
                try:
                    nr = float(sub["rate"])
                    m = self.store.get_movie(sid)
                    if m:
                        if m.rating != nr:
                            changed += 1
                            old = "无" if m.rating is None else f"{m.rating:g}"
                            report.rating_changes.append(f"{m.title or sid} {old}→{nr:g}")
                        m.rating = nr
                        rc = sub.get("rating") or {}
                        if isinstance(rc, dict):
                            m.rating_count = rc.get("count")
                        m.updated_at = now_str()
                        self.store.upsert_movie(m)
                except (ValueError, TypeError):
                    pass
        if due:
            self.store.set_state("rating_last_time", now_str())
        report.ratings_refreshed = len(todo)
        report.ratings_changed = changed

    # ---------------------------- 元数据补齐 ------------------------------
    def sync_metadata(self, report: SyncReport, *, max_items: int = 300) -> None:
        """为缺少类型的影片按需抓取 subject_abstract 补齐（限量，失败留待下次重试）。

        使用桌面端 subject_abstract（含 subtype / is_tv），避免批量请求 rexxar
        电影详情触发 IP 限流（HTTP 400 subject_ip_rate_limit）。上映日期优先来自
        已看/想看条目的 pubdate，缺失时前端年份排序回退年份。
        """
        if not self.enabled:
            return
        local_sids = self.store.local_sids()
        manual_sids = {str(v["subject_id"]) for v in self.manual_entries.values()}
        # 手动条目完全离线：补齐旧库中尚未带类型的手工影片（默认电影），不触发网络
        for entry in self.manual_entries.values():
            sid = str(entry.get("subject_id") or "")
            mov = self.store.get_movie(sid) if sid else None
            if not mov:
                continue
            media_type = normalize_media_type(
                entry.get("media_type") or entry.get("subtype") or entry.get("type"),
                entry.get("is_tv"),
            ) or "movie"
            release_date = parse_release_date(entry.get("release_date") or entry.get("pubdate"))
            changed = False
            if mov.media_type != media_type:
                mov.media_type = media_type
                changed = True
            if release_date and mov.release_date != release_date:
                mov.release_date = release_date
                mov.release_checked = release_date
                changed = True
            if not mov.meta_checked:
                mov.meta_checked = True
                changed = True
            if changed:
                mov.updated_at = now_str()
                self.store.upsert_movie(mov)
        todo = [
            m for m in self.store.all_movies()
            if not m.meta_checked and m.subject_id.isdigit() and m.subject_id not in manual_sids
        ]
        if not todo:
            return
        # 本地可播放影片优先，其余按 ID 稳定顺序
        todo.sort(key=lambda m: (m.subject_id not in local_sids, m.subject_id))
        done = 0
        consecutive_failures = 0
        for mov in todo[:max(0, max_items)]:
            sub = self.http.abstract(mov.subject_id)
            if not sub:
                consecutive_failures += 1
                if consecutive_failures >= 5:
                    report.errors.append("元数据补齐连续失败，已暂停本次补齐")
                    break
                continue
            consecutive_failures = 0
            media_type = normalize_media_type(sub.get("subtype"), sub.get("is_tv"))
            if media_type:
                mov.media_type = media_type
            mov.meta_checked = True
            mov.updated_at = now_str()
            self.store.upsert_movie(mov)
            done += 1
        report.metadata_refreshed = done

    # ------------------------ 最早上映日期校正 ----------------------------
    def sync_release_dates(self, report: SyncReport) -> None:
        """校正被豆瓣 pubdate 误当成首映日的重映/引进日期。

        豆瓣 pubdate 只给中国大陆最近一次上映日期；当它的年份晚于影片首映年份
        （``year``）时，用 Wikidata（按豆瓣 ID 精确匹配，取多国公映日期中最早
        且排除首映礼场地）校正。找不到可靠最早日期时清空 release_date，前端
        年份排序回退到首映年份，绝不再使用重映日期。
        """
        if not self.enabled or self.release_lookup is None:
            return
        manual_sids = {str(v["subject_id"]) for v in self.manual_entries.values()}
        todo = [
            m for m in self.store.all_movies()
            if m.subject_id.isdigit() and m.subject_id not in manual_sids
            and m.pubdate and is_late_release(m.pubdate, m.year)
            and m.release_checked != m.pubdate
        ]
        if not todo:
            return
        # 稳定顺序，便于分批与复现
        todo.sort(key=lambda m: m.subject_id)
        batch_size = 80
        checked = 0
        fixed = 0
        for i in range(0, len(todo), batch_size):
            chunk = todo[i:i + batch_size]
            result: Optional[Dict[str, str]]
            try:
                result = self.release_lookup.lookup([m.subject_id for m in chunk])
            except Exception:  # noqa: BLE001 - 外部源异常不应中断同步
                result = None
            failed = result is None
            if failed:
                report.errors.append("上映日期校正查询失败（下次同步重试）")
                result = {}
            pairs: List[Tuple[str, str, str]] = []
            for m in chunk:
                candidate = (result or {}).get(m.subject_id, "")
                new_date = candidate if candidate and candidate <= m.pubdate else ""
                if new_date != m.release_date:
                    fixed += 1
                # 查询失败时不记录已核验标记，下次同步重试；但仍清空已知不早的日期
                pairs.append((m.subject_id, new_date, "" if failed else m.pubdate))
            self.store.set_release_dates(pairs)
            checked += len(chunk)
            if failed:
                break
        report.release_dates_checked = checked
        report.release_dates_fixed = fixed

    # ---------------------------- 海报 ------------------------------------
    def _write_poster(self, sid: str, data: bytes) -> None:
        """原子落盘海报，避免前端读到半写入文件。"""
        final = self.poster_dir / f"{sid}.webp"
        tmp = self.poster_dir / f".{sid}.webp.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, final)

    def _valid_poster_file(self, sid: str) -> bool:
        """海报文件必须是真实图片；误存的 HTML 页面视为缺失，以便重下。"""
        path = self.poster_dir / f"{sid}.webp"
        if not path.is_file() or path.stat().st_size <= 500:
            return False
        try:
            with path.open("rb") as f:
                return is_image_bytes(f.read(32), min_bytes=1)
        except OSError:
            return False

    def _poster_url(self, url: str) -> str:
        return poster_download_url(url)

    def _detail_cover(self, sid: str) -> str:
        """带短期负缓存的 rexxar 详情封面地址，避免反复撞 403 触发多轮退避。"""
        now = time.monotonic()
        if self._detail_failures.get(sid, 0.0) > now:
            return ""
        detail = self.http.movie_detail(sid)
        url = _cover_url_of(detail) if detail else ""
        if url:
            self._detail_failures.pop(sid, None)
        else:
            self._detail_failures[sid] = now + 1800.0
        return url

    def _tmdb_cover(self, sid: str, title: str, year: Optional[int]) -> str:
        """豆瓣详情 403/无封面时，用可选 TMDB API Key 按片名+年份兜底查海报。"""
        if not self.tmdb_api_key or not title or not hasattr(self.http, "tmdb_search_poster"):
            return ""
        try:
            url = self.http.tmdb_search_poster(title, year, self.tmdb_api_key, self.tmdb_poster_size)
        except Exception as exc:  # noqa: BLE001
            log_line("poster", f"TMDB 海报查询失败: {sid} ({exc!r})")
            return ""
        if url:
            log_line("poster", f"TMDB 补齐海报地址: {sid} -> {url}")
        return url

    def sync_posters(self, report: SyncReport, *, max_resolve: int = 120,
                     local_only: bool = False) -> None:
        """补齐缺失/损坏海报（断点续传）。

        subject_abstract 不返回封面时，从 rexxar 详情、poster_overrides 或可选
        TMDB 兜底获取图片地址；照片页链接会被规范化为 CDN 图片地址，下载内容
        按魔数校验，避免把 HTML 误存为海报。

        local_only=True 时仅处理本地可播放影片（供「仅同步本地」使用），
        避免重复请求与本地无关的豆瓣详情。
        """
        t0 = time.monotonic()
        local_sids = self.store.local_sids()
        missing = [m for m in self.store.all_movies()
                   if m.subject_id and not self._valid_poster_file(m.subject_id)]
        if local_only:
            missing = [m for m in missing if m.subject_id in local_sids]
            scope = "仅本地"
        else:
            scope = "全库"
        # 本地可播放影片优先，保证用户新加的片子最先拿到海报
        missing.sort(key=lambda m: (m.subject_id not in local_sids, m.subject_id))
        log_line("poster", f"海报补齐开始({scope}): 缺失 {len(missing)} 部")
        if not missing:
            return

        # 0) 本地手动海报直接落盘（零网络、最高优先级，供豆瓣详情 403 的影片兜底）
        prefix = str(self.cfg.section("storage").get("poster_url_prefix", "/posters/"))
        renderer_posters = getattr(getattr(self, "renderer", None), "poster_paths", None)
        manual_sids = {str(v["subject_id"]) for v in self.manual_entries.values()}
        for mov in missing:
            ov = self.poster_overrides.get(mov.subject_id, "")
            if not ov or ov.startswith("http") or not Path(ov).is_file():
                continue
            try:
                data = Path(ov).read_bytes()
                if is_image_bytes(data, min_bytes=1):
                    self._write_poster(mov.subject_id, data)
                    self.store.set_cover_url(mov.subject_id, prefix + mov.subject_id + ".webp")
                    if isinstance(renderer_posters, dict):
                        renderer_posters[mov.subject_id] = prefix + mov.subject_id + ".webp"
                    report.posters_resolved += 1
                    report.posters_downloaded += 1
                    log_line("poster", f"手动海报落盘: {mov.subject_id} ({len(data)}B) <- {ov}")
                else:
                    msg = f"手动海报非图片: {mov.subject_id} <- {ov}"
                    report.poster_errors.append(msg)
                    report.errors.append(msg)
                    log_line("poster", msg)
            except OSError as exc:
                msg = f"手动海报读取失败: {mov.subject_id} <- {ov} ({exc!r})"
                report.poster_errors.append(msg)
                report.errors.append(msg)
                log_line("poster", msg)
        missing = [m for m in missing if not self._valid_poster_file(m.subject_id)]
        if not missing:
            log_line("poster", f"海报补齐结束({scope}): 手动海报已补齐, 耗时 {time.monotonic() - t0:.1f}s")
            return

        # 1) 补取/修正 cover_url（限量，避免大批量触发豆瓣限流）
        need_url = [
            m for m in missing
            if not poster_download_url(m.cover_url)
            or poster_download_url(m.cover_url) != str(m.cover_url or "").strip()
            or m.subject_id in self.poster_overrides
        ]
        for mov in need_url[:max(0, max_resolve)]:
            url = ""
            ov = self.poster_overrides.get(mov.subject_id, "")
            if ov.startswith("http"):
                url = poster_download_url(ov)
            if not url:
                # 历史误存的 HTML 照片页里带有精确的 CDN 主图地址，优先复用（含 imgN 节点）
                bad = self.poster_dir / f"{mov.subject_id}.webp"
                if bad.is_file() and bad.stat().st_size < 200_000:
                    try:
                        with bad.open("rb") as f:
                            head = f.read(64)
                        if head.lstrip().lower().startswith((b"<!doctype", b"<html")):
                            url = photo_page_image_url(bad.read_text(encoding="utf-8", errors="ignore"))
                    except OSError:
                        url = ""
            if not url:
                url = poster_download_url(mov.cover_url)
            if not url:
                # 手动条目/合成 ID 不走豆瓣详情，避免无效 403 请求
                if mov.subject_id.isdigit() and mov.subject_id not in manual_sids:
                    url = self._detail_cover(mov.subject_id)
                    if not url and self._detail_failures.get(mov.subject_id, 0.0) > time.monotonic():
                        log_line("poster", f"海报地址近期失败，跳过重试: {mov.subject_id}")
                    if not url:
                        url = self._tmdb_cover(mov.subject_id, mov.title, mov.year)
            if url:
                url = self._poster_url(url)
                self.store.set_cover_url(mov.subject_id, url)
                mov.cover_url = url
                report.posters_resolved += 1
                log_line("poster", f"补齐海报地址: {mov.subject_id} -> {url}")
            else:
                msg = f"海报地址获取失败: {mov.title or mov.subject_id} ({mov.subject_id})"
                report.poster_errors.append(msg)
                report.errors.append(msg)
                log_line("poster", msg)

        # 2) 并发下载缺失/损坏海报
        todo = [
            (m.subject_id, u)
            for m in missing
            if (u := self._poster_url(str(m.cover_url)))
        ]
        log_line("poster", f"海报下载队列({scope}): {len(todo)} 部, 并发 {max(1, self.poster_workers)}")
        if not todo:
            log_line("poster", f"海报补齐结束({scope}): 无待下载项, 耗时 {time.monotonic() - t0:.1f}s")
            return

        def work(item: Tuple[str, str]) -> Tuple[str, str, bool, int, str]:
            sid, url = item
            try:
                data = self.http.poster_bytes(url)
                if not is_image_bytes(data) and url.endswith(".webp"):
                    # 少数豆瓣图片没有 .webp 变体，回退请求原始 .jpg（内容仍可被浏览器解码）
                    data = self.http.poster_bytes(url[:-5] + ".jpg")
                if is_image_bytes(data):
                    self._write_poster(sid, data)
                    return sid, url, True, len(data), ""
                return sid, url, False, 0, "响应非图片（可能限流/重定向）"
            except Exception as exc:  # noqa: BLE001
                return sid, url, False, 0, repr(exc)

        failed = 0
        with ThreadPoolExecutor(max_workers=max(1, self.poster_workers)) as ex:
            futures = [ex.submit(work, item) for item in todo]
            for fut in as_completed(futures):
                try:
                    sid, url, ok, size, reason = fut.result()
                    if ok:
                        # 海报落盘后第一时间回写数据库 cover_url 与渲染路径，
                        # 避免 DB / 页面仍留空直到下次同步或重启。
                        self.store.set_cover_url(sid, url)
                        if isinstance(renderer_posters, dict):
                            renderer_posters[sid] = prefix + sid + ".webp"
                        log_line("poster", f"海报落盘: {sid} ({size}B) <- {url}")
                    else:
                        failed += 1
                        msg = f"海报下载失败: {sid} <- {url} ({reason})"
                        report.poster_errors.append(msg)
                        report.errors.append(msg)
                        log_line("poster", msg)
                    report.posters_downloaded += int(ok)
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    msg = f"海报任务异常: {exc!r}"
                    report.poster_errors.append(msg)
                    report.errors.append(msg)
                    log_line("poster", msg)
        log_line("poster", f"海报补齐结束({scope}): 地址补齐 {report.posters_resolved}, "
                           f"下载成功 {report.posters_downloaded}, 失败 {failed}, "
                           f"耗时 {time.monotonic() - t0:.1f}s")

    def local_poster_paths(self) -> Dict[str, str]:
        """返回 {subject_id: 本地海报文件名}，供渲染层生成 /posters/{sid}.webp。"""
        prefix = str(self.cfg.section("storage").get("poster_url_prefix", "/posters/"))
        return {
            sid: prefix + sid + ".webp"
            for sid in self.store.all_movie_sids()
            if (self.poster_dir / f"{sid}.webp").exists()
        }
