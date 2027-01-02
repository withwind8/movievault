"""片名 -> 豆瓣 subject_id 匹配，以及豆瓣数据规范化。

匹配策略：
- 豆瓣搜索按片名匹配不可靠：新版/未上映版可能淹没老版。因此：
  1) 优先使用配置里的权威 ID 覆盖 id_overrides（文件名关键词 -> subject_id）；
  2) 否则用 rexxar 搜索候选，并按"年份差 + 片名相似度"打分选最佳；
  3) 有年份时强烈惩罚年份不符的候选，避免新旧版错配。
- 已知 subject_id 时直接取详情，绝不再走搜索。
"""
from __future__ import annotations

import datetime
import re
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

from .scanner import ParsedName

# 国家/地区规范化：港澳台统一前缀（合规要求），中国别名归一
REGION_ALIAS = {
    "香港": "中国香港", "中国香港": "中国香港",
    "台湾": "中国台湾", "中国台湾": "中国台湾",
    "澳门": "中国澳门", "中国澳门": "中国澳门",
    "中国大陆": "中国大陆", "中国": "中国大陆", "大陆": "中国大陆",
}

# 国家 -> 语言推断（仅在接口未返回语言时兜底）
REGION_LANG = [
    (r"美国|英国|加拿大|澳大利亚|新西兰|爱尔兰", "英语"),
    (r"日本", "日语"), (r"韩国", "韩语"),
    (r"中国|香港|台湾|澳门", "汉语普通话"),
    (r"法国|比利时|瑞士", "法语"), (r"德国|奥地利", "德语"),
    (r"西班牙|墨西哥|阿根廷|智利|哥伦比亚", "西班牙语"),
    (r"意大利", "意大利语"), (r"印度", "印地语"),
    (r"丹麦", "丹麦语"), (r"瑞典", "瑞典语"), (r"挪威", "挪威语"), (r"芬兰", "芬兰语"),
    (r"波兰", "波兰语"), (r"荷兰", "荷兰语"), (r"俄罗斯|苏联", "俄语"),
    (r"伊朗|波斯", "波斯语"), (r"泰国", "泰语"), (r"以色列", "希伯来语"),
    (r"土耳其", "土耳其语"), (r"巴西|葡萄牙", "葡萄牙语"),
    (r"匈牙利", "匈牙利语"), (r"希腊", "希腊语"), (r"捷克", "捷克语"),
]
FILE_LANG = [
    (r"国语|国英|国粤|国台|普通话|国日|国粤日", "汉语普通话"),
    (r"日语|国日", "日语"), (r"韩语", "韩语"), (r"英语", "英语"),
    (r"粤语", "粤语"), (r"台语", "闽南语"),
    (r"波兰语", "波兰语"), (r"波斯语", "波斯语"), (r"西班牙语", "西班牙语"),
]


def norm_regions(text: str, limit: int = 3) -> List[str]:
    """'法国 德国 香港' -> ['法国','德国','中国香港']。"""
    out: List[str] = []
    for part in re.split(r"[\s/、,，]+", (text or "").strip()):
        if not part:
            continue
        part = REGION_ALIAS.get(part, part)
        if part not in out:
            out.append(part)
    return out[:limit]


def infer_languages(countries: List[str], filename: str = "", limit: int = 3) -> List[str]:
    """从国家与文件名推断语言（接口无语言字段时兜底）。"""
    langs: List[str] = []
    for country in countries:
        for pat, lang in REGION_LANG:
            if re.search(pat, country) and lang not in langs:
                langs.append(lang)
    for pat, lang in FILE_LANG:
        if re.search(pat, filename) and lang not in langs:
            langs.append(lang)
    return langs[:limit] or ["其他"]


def normalize_media_type(subtype: Any = None, is_tv: Any = None) -> str:
    """统一电影/剧集类型为 ``movie`` / ``tv``；无法判断返回空串。"""
    if isinstance(subtype, str):
        value = subtype.strip().lower()
        if value in ("tv", "show", "series", "tv_series"):
            return "tv"
        if value in ("movie", "film"):
            return "movie"
    if is_tv is True:
        return "tv"
    if is_tv is False:
        return "movie"
    return ""


_RELEASE_DATE_RE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")


def parse_release_date(value: Any) -> str:
    """解析豆瓣上映日期字段（可能为字符串或多地区列表），返回最早日期的 ``YYYY-MM-DD``。

    常见输入：``"1998-04-03(中国大陆)"``、``["1998-04-03(中国大陆)", "1997-12-19(美国)"]``；
    无法解析出完整日期时返回空串。
    """
    if value is None:
        return ""
    items = value if isinstance(value, (list, tuple, set)) else [value]
    dates: List[datetime.date] = []
    for item in items:
        if isinstance(item, dict):
            text = item.get("date") or item.get("pubdate") or item.get("release_date") or ""
        else:
            text = str(item or "")
        for m in _RELEASE_DATE_RE.finditer(text):
            try:
                dates.append(datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            except ValueError:
                continue
    return min(dates).isoformat() if dates else ""


def is_late_release(pubdate: str, year: Any) -> bool:
    """豆瓣 pubdate 是否晚于影片首映年份（通常是引进/重映日期，不是最早上映日）。"""
    if not pubdate or not year:
        return False
    try:
        pub_year = int(str(pubdate)[:4])
        first_year = int(year)
    except (ValueError, TypeError):
        return False
    return pub_year > 0 and first_year > 0 and pub_year > first_year


def initial_release_fields(pubdate: str, year: Any) -> Tuple[str, str]:
    """由豆瓣 pubdate 得到初始 (release_date, release_checked)。

    豆瓣详情/记录里的 pubdate 只代表中国大陆最近一次上映（重映片就是重映日）。
    仅当其年份不晚于首映年份时才可直接作为最早上映日期；晚于首映年份的留空，
    由同步阶段结合 Wikidata 校正，避免把重映日当首映日。
    """
    if not pubdate:
        return "", ""
    if is_late_release(pubdate, year):
        return "", ""
    return pubdate, pubdate


def _year_of(cand: Dict[str, Any]) -> Optional[int]:
    try:
        return int(str(cand.get("year") or "")[:4]) or None
    except (ValueError, TypeError):
        return None


def score_candidate(cand: Dict[str, Any], parsed: ParsedName) -> float:
    """给搜索候选打分，越高越匹配。"""
    cy = _year_of(cand)
    score = 0.0
    if parsed.year and cy:
        score -= min(abs(cy - parsed.year), 30)          # 年份差惩罚（最多 30）
    elif cy is None:
        score -= 5                                        # 无年份条目降权
    title = str(cand.get("title") or "")
    orig = str(cand.get("original_title") or "")
    sub = str(cand.get("sub_title") or "")
    if parsed.cn and (parsed.cn in title or title in parsed.cn):
        score += 12
    if parsed.en:
        pe = parsed.en.lower()
        if pe and (pe in orig.lower() or pe in sub.lower() or orig.lower().startswith(pe[:12])):
            score += 10
    return score


_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\ufeff]")
_TRAILING_PAREN_RE = re.compile(r"\s*[（(][^）)]*[）)]\s*$")


def _clean_title(text: Any) -> str:
    """去掉不可见字符与尾部括号内容（原名/年份），用于片名严格校验。"""
    t = _INVISIBLE_RE.sub("", str(text or "")).strip()
    return _TRAILING_PAREN_RE.sub("", t).strip()


def is_plausible_candidate(cand: Dict[str, Any], parsed: ParsedName) -> bool:
    """候选是否可能真的是这部影片，防止「大同」错配「天下大同」等子串误命中。

    规则：
    - 有年份时要求年份差 <= 2 年（跨平台发行常见 1 年差）；
    - 解析出中文片名时，候选中文名须与其完全一致、仅带副标题/续集后缀，
      或高度相似（>=0.82）且年份差 <= 1 年；
    - 仅解析出英文名时，不做强片名校验（豆瓣搜索已按英文名检索），只校验年份。
    """
    cy = _year_of(cand)
    if parsed.year and cy and abs(cy - parsed.year) > 2:
        return False
    cn = (parsed.cn or "").strip()
    if not cn:
        return True
    title = _clean_title(cand.get("title"))
    if not title:
        return False
    if title == cn:
        return True
    if title.startswith(cn):
        rest = title[len(cn):]
        if rest and (rest[0] in "：: -—·/" or re.match(r"^[234部集]", rest)):
            return True
    # 简繁/轻微别名差异：仅在年份高度接近时放行
    if cy and parsed.year and abs(cy - parsed.year) <= 1:
        if SequenceMatcher(None, title, cn).ratio() >= 0.82:
            return True
    return False


def pick_best(candidates: List[Dict[str, Any]], parsed: ParsedName) -> Optional[Dict[str, Any]]:
    """从候选中选出最佳；无合格候选返回 None（宁可未匹配，也不写入错配数据）。"""
    best, best_score = None, float("-inf")
    for cand in candidates:
        if not is_plausible_candidate(cand, parsed):
            continue
        s = score_candidate(cand, parsed)
        if s > best_score:
            best, best_score = cand, s
    return best


def override_sid(file_or_title: str, overrides: Dict[str, str]) -> Optional[str]:
    """文件名/片名命中任一关键词则返回其权威 subject_id（最长关键词优先）。"""
    hit = None
    for key in sorted(overrides, key=len, reverse=True):
        if key and key in file_or_title:
            hit = str(overrides[key])
            break
    return hit


def manual_entry_for_path(file_or_title: str, entries: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """文件名/片名命中手动权威条目（最长关键词优先），返回该条目配置。"""
    for key in sorted(entries or {}, key=len, reverse=True):
        if key and key in (file_or_title or ""):
            val = entries[key]
            if isinstance(val, dict) and val.get("subject_id"):
                return val
    return None


_PHOTO_PAGE_RE = re.compile(r"https?://movie\.douban\.com/photos/photo/(\d+)/?", re.I)
_CDN_IMAGE_RE = re.compile(r"^https?://img\d*\.doubanio\.com/view/photo/", re.I)
_IMAGE_EXT_RE = re.compile(r"\.(webp|jpe?g|png)(\?.*)?$", re.I)


def normalize_poster_url(url: Any) -> str:
    """把豆瓣海报地址规范化为可直接下载的图片 CDN 地址。

    豆瓣 rexxar 详情里的 ``cover`` / ``cover_url`` 有时是照片页链接
    （``https://movie.douban.com/photos/photo/<id>/``），直接下载会得到
    约 46KB 的 HTML 页面而非图片。这里按 photo id 拼出对应海报图地址，
    并拒绝其它非图片网页链接，避免把 HTML 误存为 .webp。
    """
    raw = str(url or "").strip()
    if not raw.startswith("http"):
        return ""
    m = _PHOTO_PAGE_RE.search(raw)
    if m:
        return f"https://img3.doubanio.com/view/photo/s_ratio_poster/public/p{m.group(1)}.webp"
    if _CDN_IMAGE_RE.match(raw) or _IMAGE_EXT_RE.search(raw):
        return raw
    return ""


_DOUBAN_CDN_RE = re.compile(r"^https?://img\d*\.doubanio\.com/", re.I)


def poster_download_url(url: Any) -> str:
    """把海报地址转为实际请求 URL；只规范化豆瓣 CDN，外链保持原样。"""
    raw = normalize_poster_url(url)
    if not raw or not _DOUBAN_CDN_RE.match(raw):
        return raw
    url = re.sub(r"/[mls]_ratio_poster/", "/s_ratio_poster/", raw)
    return re.sub(r"\.(jpg|jpeg|png)(\?.*)?$", ".webp", url)


_MEDIA_IMG_RE = re.compile(
    r'<img\s+class="media"\s+src="(https://img\d+\.doubanio\.com/view/photo/[^"]+)"', re.I
)


def photo_page_image_url(html_text: str) -> str:
    """从豆瓣照片页 HTML 中提取主图 CDN 地址（含正确的 imgN 节点）。"""
    m = _MEDIA_IMG_RE.search(html_text or "")
    return normalize_poster_url(m.group(1)) if m else ""


def _cover_url_of(sub: Dict[str, Any]) -> str:
    """兼容 abstract / rexxar detail 多种海报字段，只返回真正的图片地址。"""
    for key in ("pic", "cover", "cover_url"):
        val = sub.get(key)
        if isinstance(val, str):
            u = normalize_poster_url(val)
            if u:
                return u
        elif isinstance(val, dict):
            for k in ("normal", "large", "url"):
                u = normalize_poster_url(val.get(k))
                if u:
                    return u
    return ""


def parse_abstract(subject_id: str, sub: Dict[str, Any], *, filename: str = "",
                   title_hint: str = "", source: str = "douban") -> Dict[str, Any]:
    """把 subject_abstract 返回对象规范化为 Movie 可 upsert 的字典。

    abstract 典型字段：title(含 "(原名)")、year/release_year、rate、types、region、
    directors、actors、duration、short_comment、cover。
    """
    raw_title = sub.get("title") or title_hint or ""
    m = re.match(r"^(.*?)\s+[^\s].*?\(([^)]*)\)\s*$", raw_title)
    if m:
        title, orig = m.group(1).strip(), m.group(2).strip()
    else:
        title = re.sub(r"\s*\([^)]*\)\s*$", "", raw_title).strip() or title_hint
        orig = ""
    region = sub.get("region") or ""
    countries = norm_regions(region)
    langs = infer_languages(countries, filename)
    rate = sub.get("rate")
    try:
        rating = float(rate) if rate and str(rate).replace(".", "", 1).isdigit() else None
    except (ValueError, TypeError):
        rating = None
    year = None
    try:
        year = int(str(sub.get("release_year") or "")[:4]) or None
    except (ValueError, TypeError):
        pass
    rcount = sub.get("rating") or {}
    if not isinstance(rcount, dict):
        rcount = {}
    short = sub.get("short_comment") or {}
    pubdate = parse_release_date(
        sub.get("pubdate") or sub.get("pubdates") or sub.get("release_date")
    )
    release_date, release_checked = initial_release_fields(pubdate, year)
    return {
        "subject_id": subject_id,
        "title": title,
        "original_title": orig,
        "year": year,
        "rating": rating,
        "rating_count": rcount.get("count"),
        "genres": list(sub.get("types") or [])[:6],
        "countries": countries,
        "languages": langs,
        "directors": list(sub.get("directors") or [])[:5],
        "actors": list(sub.get("actors") or [])[:5],
        "cover_url": _cover_url_of(sub),
        "url": f"https://movie.douban.com/subject/{subject_id}/",
        "duration": sub.get("duration") or "",
        "summary": short.get("content", "") if isinstance(short, dict) else "",
        "media_type": normalize_media_type(sub.get("subtype"), sub.get("is_tv")),
        "pubdate": pubdate,
        "release_date": release_date,
        "release_checked": release_checked,
        "meta_checked": False,
        "source": source,
    }
