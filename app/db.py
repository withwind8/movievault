"""SQLite 存储层。

选用 SQLite：单文件、零独立服务进程、事务安全、可高效去重与增量更新。
所有写操作带事务；读操作返回模型对象或轻量字典。
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from .models import LocalFile, Movie, WatchedRecord, WishRecord

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS movies (
    subject_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    original_title TEXT NOT NULL DEFAULT '',
    year INTEGER,
    rating REAL,
    rating_count INTEGER,
    genres TEXT NOT NULL DEFAULT '[]',
    countries TEXT NOT NULL DEFAULT '[]',
    languages TEXT NOT NULL DEFAULT '[]',
    directors TEXT NOT NULL DEFAULT '[]',
    actors TEXT NOT NULL DEFAULT '[]',
    cover_url TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    duration TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'douban',
    updated_at TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT '',
    meta_checked INTEGER NOT NULL DEFAULT 0,
    pubdate TEXT NOT NULL DEFAULT '',
    release_date TEXT NOT NULL DEFAULT '',
    release_checked TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_movies_rating ON movies(rating);
CREATE INDEX IF NOT EXISTS idx_movies_year ON movies(year);

CREATE TABLE IF NOT EXISTS local_files (
    path TEXT PRIMARY KEY,          -- 相对库根的路径，唯一
    subject_id TEXT NOT NULL DEFAULT '',
    folder TEXT NOT NULL DEFAULT '',
    parsed_cn TEXT NOT NULL DEFAULT '',
    parsed_en TEXT NOT NULL DEFAULT '',
    parsed_year INTEGER,
    display_cn TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_local_sid ON local_files(subject_id);

CREATE TABLE IF NOT EXISTS watched (
    subject_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    my_rating INTEGER,
    my_date TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS wishes (
    subject_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    wish_date TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def normalize_folder(folder: str) -> str:
    """规范化相对文件夹路径：统一斜杠、去掉前导 / 与 ./，根目录返回空串。"""
    f = (folder or "").replace("\\", "/").strip()
    f = re.sub(r"^(\./|/)+", "", f)
    parts = [p for p in f.split("/") if p and p != "." and p != ".."]
    return "/".join(parts)


class Store:
    """线程安全的 SQLite 存储（Web 服务多线程 + 调度线程共用）。"""

    def __init__(self, db_path: str | os.PathLike):
        self.db_path = str(Path(db_path).expanduser())
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """兼容旧库：按需补充新增列（幂等）。"""
        with self.transaction() as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(movies)")}
            if "media_type" not in cols:
                conn.execute("ALTER TABLE movies ADD COLUMN media_type TEXT NOT NULL DEFAULT ''")
            if "meta_checked" not in cols:
                conn.execute("ALTER TABLE movies ADD COLUMN meta_checked INTEGER NOT NULL DEFAULT 0")
            if "release_date" not in cols:
                conn.execute("ALTER TABLE movies ADD COLUMN release_date TEXT NOT NULL DEFAULT ''")
            if "pubdate" not in cols:
                conn.execute("ALTER TABLE movies ADD COLUMN pubdate TEXT NOT NULL DEFAULT ''")
                # 旧库的 release_date 当时直接来自豆瓣 pubdate：先还原到 pubdate，
                # 后续由上映日期校正阶段重新判定是否为最早上映日期。
                conn.execute(
                    "UPDATE movies SET pubdate=release_date "
                    "WHERE pubdate='' AND release_date<>''"
                )
            if "release_checked" not in cols:
                conn.execute("ALTER TABLE movies ADD COLUMN release_checked TEXT NOT NULL DEFAULT ''")

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=30000")
            self._local.conn = conn
        return conn

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """写事务上下文：持锁 + commit/rollback。"""
        conn = self._connect()
        with self._write_lock:
            try:
                conn.execute("BEGIN")
                yield conn
            except Exception:
                conn.rollback()
                raise
            else:
                conn.commit()

    # ------------------------------ 状态 ----------------------------------
    def get_state(self, key: str, default: Any = None) -> Any:
        row = self._connect().execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_state(self, key: str, value: Any) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO state(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    def set_states(self, pairs: Dict[str, Any]) -> None:
        with self.transaction() as conn:
            for k, v in pairs.items():
                conn.execute(
                    "INSERT INTO state(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, str(v)),
                )

    def get_states(self) -> Dict[str, str]:
        return {r["key"]: r["value"] for r in self._connect().execute("SELECT key,value FROM state")}

    # ------------------------------ 电影 ----------------------------------
    def upsert_movie(self, movie: Movie, *, conn: Optional[sqlite3.Connection] = None) -> None:
        sql = (
            "INSERT INTO movies(subject_id,title,original_title,year,rating,rating_count,genres,countries,"
            "languages,directors,actors,cover_url,url,duration,summary,source,updated_at,media_type,meta_checked,"
            "pubdate,release_date,release_checked) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(subject_id) DO UPDATE SET "
            "title=excluded.title, original_title=excluded.original_title, year=excluded.year, "
            "rating=excluded.rating, rating_count=excluded.rating_count, genres=excluded.genres, "
            "countries=excluded.countries, languages=excluded.languages, directors=excluded.directors, "
            "actors=excluded.actors, cover_url=excluded.cover_url, url=excluded.url, "
            "duration=excluded.duration, summary=excluded.summary, source=excluded.source, "
            "updated_at=excluded.updated_at, media_type=excluded.media_type, "
            "meta_checked=excluded.meta_checked, "
            "pubdate=CASE WHEN excluded.pubdate<>'' THEN excluded.pubdate ELSE movies.pubdate END, "
            "release_date=CASE WHEN excluded.release_date<>'' THEN excluded.release_date "
            "ELSE movies.release_date END, "
            "release_checked=CASE WHEN excluded.release_checked<>'' THEN excluded.release_checked "
            "WHEN excluded.pubdate<>'' AND excluded.pubdate<>movies.pubdate THEN '' "
            "ELSE movies.release_checked END"
        )
        if conn is not None:
            conn.execute(sql, movie.to_params())
        else:
            with self.transaction() as c:
                c.execute(sql, movie.to_params())

    def upsert_movies(self, movies: Iterable[Movie]) -> int:
        n = 0
        with self.transaction() as conn:
            for m in movies:
                self.upsert_movie(m, conn=conn)
                n += 1
        return n

    def set_cover_url(self, subject_id: str, cover_url: str) -> None:
        """只补齐海报地址，不覆盖已同步的其它元数据。"""
        with self.transaction() as conn:
            conn.execute(
                "UPDATE movies SET cover_url=?, updated_at=? WHERE subject_id=?",
                (cover_url, now_str(), subject_id),
            )

    def reset_meta_checked(self) -> None:
        """一次性元数据迁移前清空检查标记，让线上同步重新补齐类型等字段。"""
        with self.transaction() as conn:
            conn.execute("UPDATE movies SET meta_checked=0")

    def set_release_dates(self, items: Iterable[Tuple[str, str, str]]) -> None:
        """写入校正后的最早上映日期与已核验的 pubdate（可为空串以回退年份）。"""
        rows = [(release_date, release_checked, now_str(), sid)
                for sid, release_date, release_checked in items]
        if not rows:
            return
        with self.transaction() as conn:
            conn.executemany(
                "UPDATE movies SET release_date=?, release_checked=?, updated_at=? WHERE subject_id=?",
                rows,
            )

    def get_movie(self, subject_id: str) -> Optional[Movie]:
        row = self._connect().execute("SELECT * FROM movies WHERE subject_id=?", (subject_id,)).fetchone()
        return Movie.from_row(row) if row else None

    def all_movies(self) -> List[Movie]:
        return [Movie.from_row(r) for r in self._connect().execute("SELECT * FROM movies")]

    def all_movie_sids(self) -> set:
        return {r["subject_id"] for r in self._connect().execute("SELECT subject_id FROM movies")}

    def delete_movie(self, subject_id: str) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM movies WHERE subject_id=?", (subject_id,))

    def prune_orphan_movies(self) -> List[str]:
        """删除既无本地文件又无已看记录的孤立元数据，返回被删除的 subject_id。

        典型来源：手动改 id_overrides 纠正错配后，旧的错误匹配条目残留在 movies 表，
        既不能播放也不在已看记录中，却会出现在页面上，属于脏数据。
        """
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT subject_id FROM movies WHERE "
                "subject_id NOT IN (SELECT DISTINCT subject_id FROM local_files WHERE subject_id<>'') "
                "AND subject_id NOT IN (SELECT subject_id FROM watched) "
                "AND subject_id NOT IN (SELECT subject_id FROM wishes)"
            ).fetchall()
            sids = [r["subject_id"] for r in rows]
            if sids:
                conn.executemany("DELETE FROM movies WHERE subject_id=?", [(s,) for s in sids])
        return sids

    # ------------------------------ 本地文件 ------------------------------
    def upsert_local_file(self, lf: LocalFile, *, conn: Optional[sqlite3.Connection] = None) -> None:
        sql = (
            "INSERT INTO local_files(path,subject_id,folder,parsed_cn,parsed_en,parsed_year,display_cn,size,mtime) "
            "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET "
            "subject_id=excluded.subject_id, folder=excluded.folder, parsed_cn=excluded.parsed_cn, "
            "parsed_en=excluded.parsed_en, parsed_year=excluded.parsed_year, "
            "display_cn=excluded.display_cn, size=excluded.size, mtime=excluded.mtime"
        )
        if conn is not None:
            conn.execute(sql, lf.to_params())
        else:
            with self.transaction() as c:
                c.execute(sql, lf.to_params())

    def all_local_paths(self) -> set:
        return {r["path"] for r in self._connect().execute("SELECT path FROM local_files")}

    def all_local_files(self) -> List[LocalFile]:
        return [LocalFile.from_row(r) for r in self._connect().execute("SELECT * FROM local_files")]

    def local_files_for_sid(self, subject_id: str) -> List[LocalFile]:
        rows = self._connect().execute(
            "SELECT * FROM local_files WHERE subject_id=? ORDER BY path", (subject_id,)
        ).fetchall()
        return [LocalFile.from_row(r) for r in rows]

    def delete_local_files(self, paths: Iterable[str]) -> int:
        paths = list(paths)
        if not paths:
            return 0
        with self.transaction() as conn:
            conn.executemany("DELETE FROM local_files WHERE path=?", [(p,) for p in paths])
        return len(paths)

    def local_sids(self) -> set:
        return {r["subject_id"] for r in self._connect().execute("SELECT DISTINCT subject_id FROM local_files") if r["subject_id"]}

    def refresh_local_stats(self, pairs: Iterable[Tuple[str, int, float]]) -> None:
        """刷新已存在本地文件的 size/mtime（扫描已获取 stat，无需额外 IO）。"""
        rows = list(pairs)
        if not rows:
            return
        with self.transaction() as conn:
            conn.executemany("UPDATE local_files SET size=?, mtime=? WHERE path=?",
                             [(size, mtime, path) for path, size, mtime in rows])

    # ------------------------------ 已看记录 ------------------------------
    def upsert_watched(self, rec: WatchedRecord, *, conn: Optional[sqlite3.Connection] = None) -> None:
        sql = (
            "INSERT INTO watched(subject_id,title,my_rating,my_date,comment,tags,updated_at) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(subject_id) DO UPDATE SET "
            "title=excluded.title, my_rating=excluded.my_rating, my_date=excluded.my_date, "
            "comment=excluded.comment, tags=excluded.tags, updated_at=excluded.updated_at"
        )
        if conn is not None:
            conn.execute(sql, rec.to_params())
        else:
            with self.transaction() as c:
                c.execute(sql, rec.to_params())

    def upsert_watched_many(self, recs: Iterable[WatchedRecord]) -> int:
        n = 0
        with self.transaction() as conn:
            for r in recs:
                self.upsert_watched(r, conn=conn)
                n += 1
        return n

    def all_watched(self) -> List[WatchedRecord]:
        return [WatchedRecord.from_row(r) for r in self._connect().execute("SELECT * FROM watched")]

    def all_watched_sids(self) -> set:
        return {r["subject_id"] for r in self._connect().execute("SELECT subject_id FROM watched")}

    def watched_fingerprints(self) -> Dict[str, tuple]:
        """返回 {sid: (my_rating, comment, tags_tuple)}，用于增量检测。"""
        return {
            r["subject_id"]: (r["my_rating"], r["comment"] or "", tuple(json.loads(r["tags"] or "[]")))
            for r in self._connect().execute("SELECT subject_id,my_rating,comment,tags FROM watched")
        }

    def delete_watched(self, sids: Iterable[str]) -> int:
        sids = list(sids)
        if not sids:
            return 0
        with self.transaction() as conn:
            conn.executemany("DELETE FROM watched WHERE subject_id=?", [(s,) for s in sids])
        return len(sids)

    # ------------------------------ 想看记录 ------------------------------
    def upsert_wish(self, rec: WishRecord, *, conn: Optional[sqlite3.Connection] = None) -> None:
        sql = (
            "INSERT INTO wishes(subject_id,title,wish_date,comment,tags,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(subject_id) DO UPDATE SET "
            "title=excluded.title, wish_date=excluded.wish_date, comment=excluded.comment, "
            "tags=excluded.tags, updated_at=excluded.updated_at"
        )
        if conn is not None:
            conn.execute(sql, rec.to_params())
        else:
            with self.transaction() as c:
                c.execute(sql, rec.to_params())

    def upsert_wishes(self, recs: Iterable[WishRecord]) -> int:
        n = 0
        with self.transaction() as conn:
            for r in recs:
                self.upsert_wish(r, conn=conn)
                n += 1
        return n

    def all_wishes(self) -> List[WishRecord]:
        return [WishRecord.from_row(r) for r in self._connect().execute("SELECT * FROM wishes")]

    def all_wish_sids(self) -> set:
        return {r["subject_id"] for r in self._connect().execute("SELECT subject_id FROM wishes")}

    def wish_fingerprints(self) -> Dict[str, tuple]:
        """返回 {sid: (wish_date, comment, tags_tuple)}，用于增量检测。"""
        return {
            r["subject_id"]: (r["wish_date"] or "", r["comment"] or "", tuple(json.loads(r["tags"] or "[]")))
            for r in self._connect().execute("SELECT subject_id,wish_date,comment,tags FROM wishes")
        }

    def delete_wishes(self, sids: Iterable[str]) -> int:
        sids = list(sids)
        if not sids:
            return 0
        with self.transaction() as conn:
            conn.executemany("DELETE FROM wishes WHERE subject_id=?", [(s,) for s in sids])
        return len(sids)

    # ------------------------------ 视图数据 ------------------------------
    def build_movies_view(self) -> List[Dict[str, Any]]:
        """合并 movies / local_files / watched 三张表，生成前端电影视图。

        只输出「有本地文件」「有已看记录」或「有想看记录」的影片；仅有元数据的孤立行不展示。
        """
        conn = self._connect()
        movies = {m.subject_id: m for m in self.all_movies()}
        watched = {w.subject_id: w for w in self.all_watched()}
        wishes = {w.subject_id: w for w in self.all_wishes()}
        files = self.all_local_files()

        # 一个 subject_id 可能对应多个本地文件：合并为一条，files/folders 列表保留全部
        local_groups: Dict[str, List[LocalFile]] = {}
        for lf in files:
            if lf.subject_id:
                local_groups.setdefault(lf.subject_id, []).append(lf)

        def folders_of(lfs: List[LocalFile]) -> List[str]:
            out = set()
            for lf in lfs:
                # 兼容历史数据中 folder 为空或带前导斜杠的情况
                raw = lf.folder or os.path.dirname(lf.path)
                out.add(normalize_folder(raw))
            return sorted(out)

        rows: Dict[str, Dict[str, Any]] = {}
        # 1) 本地影片（以 local_files 的 sid 为准）
        for sid, lfs in local_groups.items():
            m = movies.get(sid)
            w = watched.get(sid)
            ws = wishes.get(sid)
            first = lfs[0]
            rows[sid] = self._compose(sid, m, w, first, [f.path for f in lfs], folders_of(lfs),
                                      file_mtime=max((f.mtime for f in lfs), default=0.0), wish=ws)

        # 2) 仅存在于已看/想看记录、本地没有的影片
        for sid in list(watched) + [s for s in wishes if s not in watched]:
            if sid in rows:
                continue
            m = movies.get(sid)
            rows[sid] = self._compose(sid, m, watched.get(sid), None, [], [], wish=wishes.get(sid))

        # 不再展示「仅有元数据、既无本地也无已看」的孤立记录：
        # 这类记录通常是错配/改覆盖后残留的脏数据，手工补录一律绑定到实际本地文件。
        return list(rows.values())

    @staticmethod
    def _compose(sid: str, m: Optional[Movie], w: Optional[WatchedRecord],
                 first_file: Optional[LocalFile], files: List[str],
                 folders: Optional[List[str]] = None, file_mtime: float = 0.0,
                 wish: Optional[WishRecord] = None) -> Dict[str, Any]:
        """把多源数据合成一条前端电影记录。文件信息优先补齐全名。"""
        def val(attr: str, default: Any) -> Any:
            return getattr(m, attr) if m else default

        title = val("title", "") or (w.title if w else "") or (first_file.display_cn if first_file else "")
        folder_list = folders or []
        orig = val("original_title", "")
        # 历史数据里个别片子把年份误写进 original_title（如千与千寻 -> "2001"），
        # 否则前端会出现两个年份；纯 4 位年份不作为原名展示。
        if re.fullmatch(r"(?:19|20)\d{2}", (orig or "").strip()):
            orig = ""
        return {
            "subject_id": sid,
            "title": title,
            "original_title": orig,
            "year": val("year", None),
            "rating": val("rating", None),
            "rating_count": val("rating_count", None),
            "genres": val("genres", []),
            "countries": val("countries", []),
            "languages": val("languages", []),
            "directors": val("directors", []),
            "actors": val("actors", []),
            "duration": val("duration", ""),
            "summary": val("summary", ""),
            "cover": val("cover_url", ""),
            "url": val("url", "") or (f"https://movie.douban.com/subject/{sid}/" if sid else ""),
            # 前端展示字段
            "query_cn": (first_file.parsed_cn if first_file else "") or (w.title if w else ""),
            "query_en": (first_file.parsed_en if first_file else ""),
            "local": bool(first_file),
            "watched": bool(w),
            "wish": bool(wish),
            "wish_date": wish.wish_date if wish else "",
            "wish_comment": wish.comment if wish else "",
            "my_rating": w.my_rating if w else None,
            "my_date": w.my_date if w else "",
            "comment": w.comment if w else "",
            "media_type": val("media_type", ""),
            "release_date": val("release_date", ""),
            "files": files,
            "folder": folder_list[0] if folder_list else "",
            "folders": folder_list,
            "file_mtime": file_mtime,
        }

    # ------------------------------ 统计 ----------------------------------
    def counts(self) -> Dict[str, int]:
        conn = self._connect()
        def one(sql: str) -> int:
            return conn.execute(sql).fetchone()[0]
        return {
            "movies": one("SELECT COUNT(*) FROM movies"),
            "local_files": one("SELECT COUNT(*) FROM local_files"),
            "local_movies": one("SELECT COUNT(DISTINCT subject_id) FROM local_files WHERE subject_id<>''"),
            "watched": one("SELECT COUNT(*) FROM watched"),
            "wish": one("SELECT COUNT(*) FROM wishes"),
            "both": one("SELECT COUNT(*) FROM watched WHERE subject_id IN (SELECT DISTINCT subject_id FROM local_files)"),
        }

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
