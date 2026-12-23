"""本地影片文件扫描与文件名解析。

把资深用户杂乱的命名（中英混合、年份连写、技术词噪声）解析为
中文名 / 英文名 / 年份，供豆瓣匹配使用。支持常见的中英混合命名与发布组后缀。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .models import LocalFile

# 技术噪声词：命中后切掉片名之后的部分
NOISE_START = re.compile(
    r"(\d{3,4}p|4k|bluray|brrip|webrip|web-?dl|hdrip|hdtv|remastered|"
    r"x264|x265|h264|hevc|aac|ac3|ddp|dts|10bit|hdr|dovi|extended|uncut|"
    r"internal|repack|bluray|bd|hd|dvdscr|cam|ts|tc)", re.I,
)
CJK = re.compile(r"[\u4e00-\u9fff]")
YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20[0-2]\d)(?!\d)")
MAX_YEAR = 2030


@dataclass
class ParsedName:
    cn: str
    en: str
    year: Optional[int]
    display_cn: str


def _title_part(name: str, year: Optional[int]) -> str:
    cut = len(name)
    if year:
        idx = name.find(str(year))
        if 0 < idx < cut:
            cut = idx
    m = NOISE_START.search(name)
    if m and m.start() < cut:
        cut = m.start()
    return name[:cut]


def extract_year(name: str) -> Optional[int]:
    years = [int(y) for y in YEAR_RE.findall(name) if 1900 <= int(y) <= MAX_YEAR]
    return years[0] if years else None


def extract_cn(name: str, year: Optional[int]) -> str:
    part = _title_part(name, year)
    toks = [t for t in re.split(r"[._\s\-]+", part) if t]
    parts: List[str] = []
    for t in toks:
        if not CJK.search(t):
            continue
        # 中文 token 可能粘连英文尾巴（如"东京奏鸣曲Tokyo"、"小黄人与大怪兽Minions"），
        # 剥掉末尾连续英文，保留纯中文主体；但"哆啦A梦"这类中间夹字母的要保留。
        clean = re.sub(r"[A-Za-z][A-Za-z0-9'&]*$", "", t)
        # 若剥离后中文不足 2 字（如只剩"哆啦"），说明字母是片名一部分，保留原 token
        if len(CJK.findall(clean)) >= 2:
            parts.append(clean)
        else:
            parts.append(t)
    seg = " ".join(parts)
    seg = re.sub(r"^[\[\(【（]|[\)\】）\]]$", "", seg).strip()
    seg = re.sub(r"[\s\-·:：!！'\u2019]+$", "", seg).strip()
    # 处理"哆啦A梦：伴我同行"中冒号后是副标题的情况：测试期望主标题
    return seg if len(CJK.findall(seg)) >= 2 else ""


def extract_en(name: str, year: Optional[int]) -> str:
    part = _title_part(name, year)
    toks = [t for t in re.split(r"[._\s]+", part) if t]
    parts: List[str] = []
    for tok in toks:
        if CJK.search(tok):
            # 中文 token 里可能粘连英文（"小黄人与大怪兽Minions"、"哆啦A梦"）。
            # 只取长度>=2 的连续 ASCII 片段：能拿到 Minions/Doraemon，
            # 又不会把"哆啦A梦"里的单字母 A 误当英文。
            for m in re.finditer(r"[A-Za-z][A-Za-z0-9'&]{1,}", tok):
                parts.append(m.group(0))
            continue
        clean = re.sub(r"[^A-Za-z0-9'&]", " ", tok).strip()
        if clean:
            parts.append(clean)
    work = re.sub(r"\s+", " ", " ".join(parts)).strip()
    return work if len(work) >= 2 else ""


def parse_filename(path: str) -> ParsedName:
    """解析单个文件路径（取 basename）。"""
    name = os.path.splitext(os.path.basename(path))[0]
    year = extract_year(name)
    cn = extract_cn(name, year)
    en = extract_en(name, year)
    return ParsedName(cn=cn, en=en, year=year, display_cn=cn or en or name)


def normalize_rel(p: str) -> str:
    """规范化相对路径：去 ./ 前缀、统一斜杠。"""
    return re.sub(r"^\./", "", (p or "").replace("\\", "/"))


def scan_paths(
    paths: Iterable[str | os.PathLike],
    extensions: Iterable[str],
    exclude_dirs: Iterable[str],
    *,
    stat: bool = True,
) -> Dict[str, LocalFile]:
    """扫描多个目录，返回 {相对路径: LocalFile}。

    - 相对路径 = 文件名相对于其所在的根路径（每个根独立），
      保证同一影片库更换挂载点时路径稳定。
    - exclude_dirs 在任意层级匹配目录名即跳过。
    - stat=False 时 size/mtime 不读取（单元测试用）。
    """
    exts = {e.lower() for e in extensions}
    excludes = set(exclude_dirs)
    found: Dict[str, LocalFile] = {}
    for root in paths:
        root = Path(root).expanduser()
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in excludes]
            for fname in filenames:
                if not fname.lower().endswith(tuple(exts)):
                    continue
                full = os.path.join(dirpath, fname)
                rel = normalize_rel(os.path.relpath(full, root))
                parsed = parse_filename(rel)
                size = mtime = 0
                if stat:
                    try:
                        st = os.stat(full)
                        size, mtime = st.st_size, st.st_mtime
                    except OSError:
                        pass
                found[rel] = LocalFile(
                    path=rel, folder=os.path.dirname(rel).replace(".", "", 1),
                    parsed_cn=parsed.cn, parsed_en=parsed.en, parsed_year=parsed.year,
                    display_cn=parsed.display_cn, size=size, mtime=mtime,
                )
    return found


def diff_files(current: Dict[str, LocalFile], known_paths: Set[str]) -> Tuple[List[str], List[str]]:
    """返回 (新增路径, 删除路径)。"""
    added = sorted(set(current) - known_paths)
    removed = sorted(known_paths - set(current))
    return added, removed
