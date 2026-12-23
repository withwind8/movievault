"""本地媒体定位、字幕发现与转码（SRT/ASS -> WebVTT）、HTTP Range 解析。

安全要点：
- 播放/字幕只按数据库登记的相对路径定位文件，绝不接受客户端传入的路径；
- 定位时校验 realpath 必须落在 ``library.paths`` 各根目录内，拒绝 ``..``、
  绝对路径与符号链接逃逸。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SUBTITLE_EXTS = (".srt", ".ass", ".ssa", ".vtt")
MIME_BY_EXT = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mkv": "video/x-matroska",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".wmv": "video/x-ms-wmv",
    ".flv": "video/x-flv",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".rmvb": "application/vnd.rn-realmedia-vbr",
    ".rm": "application/vnd.rn-realmedia",
}

# 字幕文件名后缀 -> (语言码, 展示名)，靠前优先匹配
_LANG_RULES: Tuple[Tuple[Tuple[str, ...], str, str], ...] = (
    (("zh", "chs", "cht", "chi", "zho", "chinese", "中文", "简体", "繁体", "简中", "繁中", "中英", "双语"), "zh", "中文"),
    (("en", "eng", "english", "英文"), "en", "English"),
    (("ja", "jpn", "jp", "japanese", "日文", "日语"), "ja", "日本語"),
    (("ko", "kor", "korean", "韩文", "韩语"), "ko", "한국어"),
    (("fr", "fra", "fre", "french"), "fr", "Français"),
    (("de", "ger", "deu", "german"), "de", "Deutsch"),
    (("es", "spa", "spanish"), "es", "Español"),
    (("ru", "rus", "russian"), "ru", "Русский"),
)


class RangeError(ValueError):
    """Range 头语法非法或范围越界（应返回 416）。"""


@dataclass
class SubtitleInfo:
    path: Path
    label: str
    lang: str


def guess_video_mime(path: Path | str) -> str:
    ext = Path(str(path)).suffix.lower()
    return MIME_BY_EXT.get(ext, "application/octet-stream")


def safe_local_path(library_paths: Iterable[str], rel_path: str) -> Optional[Path]:
    """把数据库中的相对路径安全解析为库目录下的真实文件路径。

    返回 None 表示非法路径（绝对路径 / 含 ..）或文件不存在、越界。
    """
    rel = (rel_path or "").replace("\\", "/")
    if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        return None
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    rel_clean = "/".join(parts)
    for root in library_paths:
        if not root:
            continue
        try:
            root_real = os.path.realpath(os.path.expanduser(str(root)))
            candidate = os.path.realpath(os.path.join(root_real, rel_clean))
            if os.path.commonpath([root_real, candidate]) != root_real:
                continue
            if os.path.isfile(candidate):
                return Path(candidate)
        except (OSError, ValueError):
            continue
    return None


def _subtitle_lang(stem_tail: str, fallback_index: int) -> Tuple[str, str]:
    """从字幕文件名多出来的后缀（如 'zh'、'en'）推断语言。"""
    if not (stem_tail or "").strip():
        return "und", "默认字幕"
    tokens = [t for t in re.split(r"[._\-\s]+", stem_tail.lower()) if t]
    for token in tokens:
        for aliases, code, name in _LANG_RULES:
            if token in aliases:
                return code, name
    return "und", f"字幕 {fallback_index}"


def discover_subtitles(video_path: Path | str,
                       dir_cache: Optional[Dict[str, List[str]]] = None) -> List[SubtitleInfo]:
    """发现与视频同目录、同主体名的字幕文件（含 ``片名.zh.srt`` 这类语言后缀）。"""
    vp = Path(video_path)
    vstem = vp.stem
    dirname = str(vp.parent)
    try:
        if dir_cache is not None and dirname in dir_cache:
            names = dir_cache[dirname]
        else:
            names = os.listdir(dirname)
            if dir_cache is not None:
                dir_cache[dirname] = names
    except OSError:
        return []

    found: List[Tuple[str, Path]] = []
    vstem_low = vstem.lower()
    for name in names:
        p = Path(name)
        if p.suffix.lower() not in SUBTITLE_EXTS:
            continue
        stem_low = p.stem.lower()
        # 精确同名，或 视频名 + 分隔符 + 语言/标记
        if stem_low != vstem_low and not stem_low.startswith(vstem_low + ".") and not stem_low.startswith(vstem_low + "_") and not stem_low.startswith(vstem_low + "-"):
            continue
        tail = p.stem[len(vstem):].lstrip("._- ")
        found.append((tail, vp.parent / name))

    # 同名无后缀的最优先，其余按文件名排序；中文靠前
    def sort_key(item: Tuple[str, Path]) -> Tuple[int, str, str]:
        tail, path = item
        code, _ = _subtitle_lang(tail, 0)
        return (0 if tail == "" else 1, 0 if code == "zh" else 1, path.name.lower())

    found.sort(key=sort_key)
    out: List[SubtitleInfo] = []
    used_labels: Dict[str, int] = {}
    for i, (tail, path) in enumerate(found, start=1):
        code, name = _subtitle_lang(tail, i)
        label = name
        if label in used_labels:
            used_labels[label] += 1
            label = f"{name} ({used_labels[label]})"
        else:
            used_labels[label] = 1
        out.append(SubtitleInfo(path=path, label=label, lang=code))
    return out


def list_subtitles(video_path: Path | str,
                   dir_cache: Optional[Dict[str, List[str]]] = None) -> List[Dict[str, Any]]:
    """供前端展示的字幕清单（不含服务器绝对路径）。"""
    return [
        {"index": i, "label": s.label, "lang": s.lang}
        for i, s in enumerate(discover_subtitles(video_path, dir_cache))
    ]


def resolve_subtitle(video_path: Path | str, index: int) -> Optional[Path]:
    subs = discover_subtitles(video_path)
    if 0 <= index < len(subs):
        return subs[index].path
    return None


# ----------------------------- 字幕格式转换 -------------------------------

def decode_subtitle_bytes(data: bytes) -> str:
    """尽量稳健地解码字幕字节（UTF-8 / UTF-16 BOM / GB18030 / Big5）。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", "replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


_TS_FULL = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?\s*$")
_TS_HOUR = re.compile(r"^\s*(\d+):(\d{1,2})(?:[.,](\d{1,3}))?\s*$")


def _parse_ts(text: str) -> Optional[int]:
    """解析时间戳为毫秒：支持 H:MM:SS.mmm、MM:SS.mmm、H:MM:SS。"""
    m = _TS_FULL.match(text)
    if m:
        h = int(m.group(1) or 0)
        mi = int(m.group(2))
        se = int(m.group(3))
        frac = m.group(4) or "0"
        ms = int(frac.ljust(3, "0")[:3])
        return h * 3600000 + mi * 60000 + se * 1000 + ms
    m = _TS_HOUR.match(text)
    if m:  # 只有两段时按 MM:SS 处理
        mi = int(m.group(1))
        se = int(m.group(2))
        frac = m.group(3) or "0"
        ms = int(frac.ljust(3, "0")[:3])
        return mi * 60000 + se * 1000 + ms
    return None


def _to_vtt_ts(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, millis = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{millis:03d}"


def _clean_cue_line(line: str) -> str:
    # <font> 标签在 WebVTT 中不识别，去掉标签保留文字；其余常见标签（i/b/u）保留
    return re.sub(r"</?font[^>]*>", "", line, flags=re.I)


def srt_to_vtt(text: str) -> str:
    """SRT 文本转 WebVTT 文本（HTML 风格的 cue 文本兼容）。"""
    norm = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    out: List[str] = ["WEBVTT", ""]
    for block in re.split(r"\n\s*\n", norm):
        lines = [ln for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        ti = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if ti is None:
            continue
        left, right = lines[ti].split("-->", 1)
        # 时间行后半部分可能带坐标/样式，去掉第一个空白后的附加信息
        right_clean = right.strip().split(" ")[0]
        a = _parse_ts(left)
        b = _parse_ts(right_clean)
        if a is None or b is None or b <= a:
            continue
        body = [_clean_cue_line(ln) for ln in lines[ti + 1:]]
        if not body:
            continue
        out.append(f"{_to_vtt_ts(a)} --> {_to_vtt_ts(b)}")
        out.extend(body)
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _ass_clean_text(text: str) -> str:
    t = re.sub(r"\{[^}]*\}", "", text)          # {\...} 样式/绘图指令
    t = t.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    return t.strip()


def ass_to_vtt(text: str) -> str:
    """ASS/SSA 文本转 WebVTT（取纯文本对白，忽略样式与特效）。"""
    norm = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    fields = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"]
    out: List[str] = ["WEBVTT", ""]
    in_events = False
    for raw in norm.split("\n"):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            continue
        low = line.lower()
        if low.startswith("format:"):
            fields = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
            continue
        if not low.startswith("dialogue:"):
            continue
        payload = line.split(":", 1)[1].lstrip()
        parts = payload.split(",", len(fields) - 1)
        if len(parts) < len(fields):
            continue
        rec = dict(zip(fields, parts))
        a = _parse_ts(rec.get("start", ""))
        b = _parse_ts(rec.get("end", ""))
        if a is None or b is None or b <= a:
            continue
        cue = _ass_clean_text(rec.get("text", ""))
        if not cue:
            continue
        out.append(f"{_to_vtt_ts(a)} --> {_to_vtt_ts(b)}")
        out.extend(cue.split("\n"))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def subtitle_to_vtt(data: bytes, suffix: str = "") -> str:
    """把字幕文件字节转为 WebVTT 文本。"""
    text = decode_subtitle_bytes(data)
    ext = (suffix or "").lower()
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped[:6].upper() == "WEBVTT":
        return stripped.replace("\r\n", "\n")
    if ext in (".ass", ".ssa") or "[events]" in text.lower() or "dialogue:" in text.lower():
        return ass_to_vtt(text)
    return srt_to_vtt(text)


# ----------------------------- HTTP Range ---------------------------------

def parse_range(header: Optional[str], size: int) -> Optional[Tuple[int, int]]:
    """解析单段 ``Range: bytes=...``，返回闭区间 (start, end)。

    - 无 Range 头或多段范围返回 None（调用方按 200 全量响应）；
    - 语法非法或越界抛 ``RangeError``（调用方返回 416）。
    """
    if not header:
        return None
    value = header.strip()
    if not value.lower().startswith("bytes="):
        return None
    spec = value[6:].strip()
    if not spec or "," in spec or "-" not in spec:
        if spec and "," not in spec:
            raise RangeError("invalid range")
        return None
    if size <= 0:
        raise RangeError("empty file")
    start_s, end_s = (x.strip() for x in spec.split("-", 1))
    if start_s == "":
        if not end_s.isdigit():
            raise RangeError("invalid suffix range")
        suffix = int(end_s)
        if suffix <= 0:
            raise RangeError("invalid suffix range")
        start = max(0, size - suffix)
        end = size - 1
    else:
        if not start_s.isdigit():
            raise RangeError("invalid range start")
        start = int(start_s)
        if end_s == "":
            end = size - 1
        else:
            if not end_s.isdigit():
                raise RangeError("invalid range end")
            end = min(int(end_s), size - 1)
        if start >= size or start > end:
            raise RangeError("range not satisfiable")
    return start, end
