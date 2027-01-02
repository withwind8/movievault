"""数据模型定义。

一部电影在库中的最终视图由三部分数据合并而成：
- Movie        豆瓣元数据（评分/类型/国家/海报等），以 subject_id 为主键
- LocalFile    本地影片文件（同一部电影可能有多个文件/版本）
- WatchedRecord 豆瓣"已看"记录（我的评分/观看日期/短评）
- WishRecord    豆瓣"想看"记录（收藏想看的日期/备注/标签）

存储层用三张表分别保存，渲染时按 subject_id 合并，避免数据冗余与串位。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _jload(value: Any) -> List[str]:
    """把数据库里的 JSON 文本还原为列表；兼容空值/旧数据。"""
    if not value:
        return []
    if isinstance(value, list):
        return value
    try:
        out = json.loads(value)
        return out if isinstance(out, list) else []
    except (ValueError, TypeError):
        return []


def _jdump(value: List[str]) -> str:
    return json.dumps(value or [], ensure_ascii=False)


@dataclass
class Movie:
    """豆瓣电影元数据（subject_id 为唯一标识）。"""
    subject_id: str
    title: str = ""
    original_title: str = ""
    year: Optional[int] = None
    rating: Optional[float] = None
    rating_count: Optional[int] = None
    genres: List[str] = field(default_factory=list)
    countries: List[str] = field(default_factory=list)
    languages: List[str] = field(default_factory=list)
    directors: List[str] = field(default_factory=list)
    actors: List[str] = field(default_factory=list)
    cover_url: str = ""
    url: str = ""
    duration: str = ""
    summary: str = ""
    media_type: str = ""            # movie | tv | ""
    meta_checked: bool = False      # 是否已从豆瓣详情/记录补齐类型等元数据
    pubdate: str = ""               # 豆瓣 pubdate（中国大陆最近一次上映，重映时是重映日）
    release_date: str = ""          # 经校正的最早上映日期 YYYY-MM-DD（缺失为空，回退年份）
    release_checked: str = ""       # 已核验过的 pubdate 值（缓存校正结果，避免重复查询）
    source: str = "douban"          # douban | local | manual
    updated_at: str = ""

    @classmethod
    def from_row(cls, row: Any) -> "Movie":
        return cls(
            subject_id=row["subject_id"],
            title=row["title"] or "",
            original_title=row["original_title"] or "",
            year=row["year"],
            rating=row["rating"],
            rating_count=row["rating_count"],
            genres=_jload(row["genres"]),
            countries=_jload(row["countries"]),
            languages=_jload(row["languages"]),
            directors=_jload(row["directors"]),
            actors=_jload(row["actors"]),
            cover_url=row["cover_url"] or "",
            url=row["url"] or "",
            duration=row["duration"] or "",
            summary=row["summary"] or "",
            media_type=row["media_type"] or "",
            meta_checked=bool(row["meta_checked"]),
            pubdate=row["pubdate"] or "",
            release_date=row["release_date"] or "",
            release_checked=row["release_checked"] or "",
            source=row["source"] or "douban",
            updated_at=row["updated_at"] or "",
        )

    def to_params(self) -> tuple:
        """返回与 UPSERT SQL 占位符顺序一致的参数元组。"""
        return (
            self.subject_id, self.title, self.original_title, self.year,
            self.rating, self.rating_count, _jdump(self.genres), _jdump(self.countries),
            _jdump(self.languages), _jdump(self.directors), _jdump(self.actors),
            self.cover_url, self.url, self.duration, self.summary, self.source, self.updated_at,
            self.media_type, int(bool(self.meta_checked)),
            self.pubdate, self.release_date, self.release_checked,
        )


@dataclass
class LocalFile:
    """本地影片文件。path（相对库根）为唯一标识。"""
    path: str
    subject_id: str = ""            # 可为空：未匹配到豆瓣条目的文件
    folder: str = ""
    parsed_cn: str = ""
    parsed_en: str = ""
    parsed_year: Optional[int] = None
    display_cn: str = ""
    size: int = 0
    mtime: float = 0.0

    @classmethod
    def from_row(cls, row: Any) -> "LocalFile":
        return cls(
            path=row["path"], subject_id=row["subject_id"] or "", folder=row["folder"] or "",
            parsed_cn=row["parsed_cn"] or "", parsed_en=row["parsed_en"] or "",
            parsed_year=row["parsed_year"], display_cn=row["display_cn"] or "",
            size=row["size"] or 0, mtime=row["mtime"] or 0.0,
        )

    def to_params(self) -> tuple:
        return (
            self.path, self.subject_id, self.folder, self.parsed_cn, self.parsed_en,
            self.parsed_year, self.display_cn, self.size, self.mtime,
        )


@dataclass
class WishRecord:
    """豆瓣想看记录。"""
    subject_id: str
    title: str = ""
    wish_date: str = ""                 # YYYY-MM-DD HH:MM:SS（兼容旧的纯日期）
    comment: str = ""
    tags: List[str] = field(default_factory=list)
    updated_at: str = ""

    @classmethod
    def from_row(cls, row: Any) -> "WishRecord":
        return cls(
            subject_id=row["subject_id"], title=row["title"] or "",
            wish_date=row["wish_date"] or "",
            comment=row["comment"] or "", tags=_jload(row["tags"]),
            updated_at=row["updated_at"] or "",
        )

    def to_params(self) -> tuple:
        return (
            self.subject_id, self.title, self.wish_date,
            self.comment, _jdump(self.tags), self.updated_at,
        )

    def fingerprint(self) -> tuple:
        """用于变化检测的指纹：想看时间 + 备注 + 标签。"""
        return (self.subject_id, self.wish_date, self.comment, tuple(self.tags))


@dataclass
class WatchedRecord:
    """豆瓣已看记录。"""
    subject_id: str
    title: str = ""
    my_rating: Optional[int] = None     # 1-5 星
    my_date: str = ""                   # YYYY-MM-DD HH:MM:SS（兼容旧的纯日期）
    comment: str = ""
    tags: List[str] = field(default_factory=list)
    updated_at: str = ""

    @classmethod
    def from_row(cls, row: Any) -> "WatchedRecord":
        return cls(
            subject_id=row["subject_id"], title=row["title"] or "",
            my_rating=row["my_rating"], my_date=row["my_date"] or "",
            comment=row["comment"] or "", tags=_jload(row["tags"]),
            updated_at=row["updated_at"] or "",
        )

    def to_params(self) -> tuple:
        return (
            self.subject_id, self.title, self.my_rating, self.my_date,
            self.comment, _jdump(self.tags), self.updated_at,
        )

    def fingerprint(self) -> tuple:
        """用于变化检测的指纹：评价 + 短评 + 标签。"""
        return (self.subject_id, self.my_rating, self.comment, tuple(self.tags))
