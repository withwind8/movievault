"""最早上映日期校正：用 Wikidata 修正豆瓣 pubdate 只给大陆重映/引进日期的问题。

豆瓣电影详情与观影记录的 ``pubdate`` 只返回中国大陆最近一次上映日期：
对有重映的影片（例如《机器人总动员》2026-08-19 中国大陆重映）它给出的是
重映日期，而不是 2008-06-27 的首映日期；豆瓣桌面条目页虽有多地区完整列表，
但受反爬风控无法稳定抓取。

本模块通过 Wikidata 按豆瓣电影 ID（P4529）精确匹配条目，读取其 P577（上映/
发行日期）声明：
- 仅采用精确到日（precision >= 11）的日期；
- 排除首映礼/电影节等场地（place 限定符不是国家/地区）；
- 多个国家/地区日期取最早，得到与豆瓣「多地区上映日期取最早」语义一致的
  最早公映日期。
"""
from __future__ import annotations

import datetime
import json
import re
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "MovieVault/1.0 (https://github.com/withwind8/movievault)"
# 国家（Q6256）、主权国家（Q3624078）、政权/国家实体（Q7275）
COUNTRY_TYPE_IDS = ("Q6256", "Q3624078", "Q7275")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_QID_RE = re.compile(r"^Q\d+$")


def _qid_from_uri(uri: str) -> str:
    qid = str(uri or "").rsplit("/", 1)[-1]
    return qid if _QID_RE.match(qid) else ""


def _statements_query(subject_ids: List[str]) -> str:
    values = " ".join(f'"{sid}"' for sid in subject_ids)
    return (
        "SELECT ?sid ?date ?prec ?place WHERE { "
        f"VALUES ?sid {{ {values} }} "
        "?item wdt:P4529 ?sid. "
        "?item p:P577 ?st. "
        "?st psv:P577 ?val. "
        "?val wikibase:timeValue ?date; wikibase:timePrecision ?prec. "
        "OPTIONAL { ?st pq:P291 ?place. } "
        "}"
    )


def _country_query(place_qids: List[str]) -> str:
    values = " ".join(f"wd:{qid}" for qid in place_qids)
    types = " ".join(f"wd:{qid}" for qid in COUNTRY_TYPE_IDS)
    return (
        "SELECT DISTINCT ?place WHERE { "
        f"VALUES ?place {{ {values} }} "
        "?place wdt:P31 ?type. "
        f"VALUES ?type {{ {types} }} "
        "}"
    )


def _valid_date(text: str) -> bool:
    if not _DATE_RE.match(text or ""):
        return False
    try:
        datetime.date.fromisoformat(text)
        return True
    except ValueError:
        return False


def _batched(items: List[str], size: int) -> Iterable[List[str]]:
    for i in range(0, len(items), max(1, size)):
        yield items[i:i + size]


class WikidataReleaseLookup:
    """批量查询 Wikidata，返回每个豆瓣 ID 的最早公映日期（YYYY-MM-DD）。

    ``fetch`` 可注入用于测试：接收 SPARQL 查询串，返回已解析的 JSON dict。
    """

    def __init__(self, fetch: Optional[Callable[[str], Any]] = None, *,
                 timeout: int = 60, retries: int = 2, batch_size: int = 80,
                 sleep: Callable[[float], None] = time.sleep):
        self._fetch = fetch or self._http_post
        self.timeout = timeout
        self.retries = retries
        self.batch_size = batch_size
        self._sleep = sleep

    def _http_post(self, query: str) -> Any:
        body = urllib.parse.urlencode({"query": query, "format": "json"}).encode("utf-8")
        req = urllib.request.Request(
            SPARQL_ENDPOINT, data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/sparql-results+json",
                "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def _query(self, query: str) -> Optional[List[Dict[str, Any]]]:
        for attempt in range(self.retries + 1):
            try:
                data = self._fetch(query)
                if isinstance(data, dict):
                    rows = (data.get("results") or {}).get("bindings")
                    if isinstance(rows, list):
                        return rows
            except Exception:  # noqa: BLE001 - 网络/解析失败统一重试
                pass
            if attempt < self.retries:
                self._sleep(2.0 * (2 ** attempt))
        return None

    def lookup(self, subject_ids: Iterable[str]) -> Optional[Dict[str, str]]:
        """返回 {subject_id: 最早日期}；查询失败返回 None（调用方不缓存失败结果）。"""
        ids = sorted({str(s) for s in subject_ids if str(s).isdigit()})
        if not ids:
            return {}
        result: Dict[str, str] = {}
        for chunk in _batched(ids, self.batch_size):
            rows = self._query(_statements_query(chunk))
            if rows is None:
                return None
            by_sid: Dict[str, List[tuple]] = {}
            places: Set[str] = set()
            for row in rows:
                sid = str((row.get("sid") or {}).get("value") or "")
                date = str((row.get("date") or {}).get("value") or "")[:10]
                try:
                    prec = int((row.get("prec") or {}).get("value") or 0)
                except (TypeError, ValueError):
                    continue
                qid = _qid_from_uri((row.get("place") or {}).get("value", ""))
                if not sid:
                    continue
                by_sid.setdefault(sid, []).append((date, prec, qid))
                if qid:
                    places.add(qid)
            countries: Set[str] = set()
            if places:
                country_rows = self._query(_country_query(sorted(places)))
                if country_rows is None:
                    return None
                for row in country_rows:
                    qid = _qid_from_uri((row.get("place") or {}).get("value", ""))
                    if qid:
                        countries.add(qid)
            for sid, statements in by_sid.items():
                best = ""
                for date, prec, place in statements:
                    if prec < 11 or not _valid_date(date):
                        continue
                    if place and place not in countries:
                        continue  # 首映礼/电影节等非国家/地区场地
                    if not best or date < best:
                        best = date
                if best:
                    result[sid] = best
        return result
