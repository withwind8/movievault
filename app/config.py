"""配置加载与校验。

设计要点：
- 单一配置文件 config.yaml（YAML），提供合理默认值，用户只需覆盖关心的项。
- 支持环境变量覆盖，适配 Docker 与各类容器/主机：任意配置项可用 ``MOVIEVAULT_`` 前缀 +
  下划线大写路径覆盖，例如 ``MOVIEVAULT_SERVER_PORT``、``MOVIEVAULT_DOUBAN_USER_ID``。
- 路径类配置支持 ``~`` 展开与环境变量插值 ``${VAR}``。
- 只依赖 PyYAML（缺失时给出清晰错误）；其余全部使用标准库。
"""
from __future__ import annotations

import os
import re
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

try:
    import yaml
except ImportError:  # pragma: no cover - 运行环境未安装时给出明确提示
    yaml = None


ENV_PREFIX = "MOVIEVAULT_"
_ENV_INTERP = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# 这些配置键即使环境变量值是纯数字，也必须保留为字符串（ID/令牌/时间等）
STRING_KEYS = {"user_id", "api_token", "notify_token", "nickname", "status",
               "page_title", "page_subtitle", "cron_at", "sqlite_name", "poster_url_prefix",
               "password", "tmdb_api_key"}
# 手动条目与海报覆盖的 subject_id 格式（与服务端路由白名单一致）
MANUAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR"})


class ConfigError(RuntimeError):
    """配置错误（文件缺失、格式错误、必填项缺失等）。"""


# 默认配置：与 config.example.yaml 保持一致，是唯一事实来源。
DEFAULTS: Dict[str, Any] = {
    "library": {
        "paths": ["/movies"],
        "video_extensions": [".mp4", ".mkv", ".avi", ".rmvb", ".mov", ".wmv", ".flv", ".ts", ".m2ts"],
        "exclude_dirs": [".git", ".workbuddy", "posters", "movie-vault"],
        "scan_on_start": True,
    },
    "douban": {
        "enabled": True,
        "user_id": "",
        "nickname": "",
        "status": "done",
        "page_size": 50,
        "sync_my_rating": True,
        "id_overrides": {},
        # 豆瓣未收录/搜索错配影片的手动权威条目（键为文件名子串，值为完整元数据）
        "manual_entries": {},
        # 海报地址兜底：{subject_id: 图片URL 或容器内本地图片路径}
        "poster_overrides": {},
    },
    "storage": {
        "data_dir": "/data",
        "sqlite_name": "library.db",
        "poster_dir": "/data/posters",
        "poster_url_prefix": "/posters/",
    },
    "server": {
        "host": "0.0.0.0",
        "port": 8080,
        "page_title": "私人电影库",
        "page_subtitle": "",
        "api_token": "",
        "public_base_url": "",
    },
    "scheduler": {
        "enabled": True,
        "mode": "interval",
        "interval_hours": 6,
        "cron_at": "03:30",
        "run_on_start": True,
        "rating_refresh_days": 7,
        "rebuild_after_sync": True,
    },
    "network": {
        "timeout": 25,
        "retries": 3,
        "request_delay": 0.6,
        "delay_jitter": 0.4,
        "backoff_base": 2.0,
        "circuit_threshold": 3,
        "circuit_cooldown": 60,
        "poster_workers": 4,
        "user_agents": [],
        # 可选：豆瓣详情 403 时用 TMDB 兜底查海报（免费 API Key）
        "tmdb_api_key": "",
        "tmdb_poster_size": "w500",
    },
    "notifier": {
        "enabled": False,
        "webhook_path": "/api/notify",
        "debounce_seconds": 8,
        "notify_token": "",
    },
    "auth": {
        "password": "",
        "session_days": 7,
        "cookie_secure": False,
        "max_failed_attempts": 5,
        "lockout_seconds": 300,
    },
    "logging": {"level": "INFO", "file": ""},
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """递归合并字典，override 覆盖 base（只合并双方都是 dict 的层级）。"""
    out = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _interp(value: Any) -> Any:
    """对字符串做 ${VAR} 环境变量插值；递归处理 list/dict。"""
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            return os.environ.get(m.group(1), "")
        return _ENV_INTERP.sub(repl, value)
    if isinstance(value, list):
        return [_interp(v) for v in value]
    if isinstance(value, dict):
        return {k: _interp(v) for k, v in value.items()}
    return value


def _coerce(raw: str) -> Any:
    """把环境变量字符串转成合适的 Python 类型。"""
    low = raw.strip().lower()
    if low in ("true", "yes", "1", "on"):
        return True
    if low in ("false", "no", "0", "off"):
        return False
    if re.fullmatch(r"-?\d+", raw.strip()):
        return int(raw.strip())
    if re.fullmatch(r"-?\d+\.\d+", raw.strip()):
        return float(raw.strip())
    if raw.startswith("[") and raw.endswith("]"):
        return [x.strip() for x in raw[1:-1].split(",") if x.strip()]
    return raw


def _env_to_path(env_suffix: str, cfg: Dict[str, Any]) -> Optional[List[str]]:
    """把环境变量后缀（如 'DOUBAN_USER_ID'）映射到配置键路径。

    难点：键名本身含下划线（user_id、video_extensions、page_title...），
    不能简单 split('_')。策略：在分析树中做贪心匹配——从剩余片段中尝试
    拼接 1~N 段（用下划线连接）去匹配当前层的某个键，优先最长匹配。
    """
    parts = env_suffix.lower().split("_")

    def walk(node: Dict[str, Any], remaining: List[str]) -> Optional[List[str]]:
        # 尝试把 remaining 的前 k 段拼成一个键，k 从大到小（最长键优先）
        for k in range(len(remaining), 0, -1):
            candidate = "_".join(remaining[:k])
            if candidate not in node:
                continue
            rest = remaining[k:]
            if not rest:
                return [candidate]
            child = node[candidate]
            if isinstance(child, dict):
                sub = walk(child, rest)
                if sub is not None:
                    return [candidate] + sub
        return None

    return walk(cfg, parts)


def _apply_env(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """用 MOVIEVAULT_ 前缀的环境变量覆盖配置（支持键名含下划线）。"""
    for env_key, env_val in os.environ.items():
        if not env_key.startswith(ENV_PREFIX):
            continue
        path = _env_to_path(env_key[len(ENV_PREFIX):], cfg)
        if not path:
            continue
        node: Dict[str, Any] = cfg
        for part in path[:-1]:
            node = node[part]
        if not isinstance(node.get(path[-1]), dict):
            # 这些键语义上必须是字符串（数字 ID 不能被 _coerce 转成 int）
            node[path[-1]] = env_val if path[-1] in STRING_KEYS else _coerce(env_val)
    return cfg


@dataclass
class Config:
    """配置对象，支持属性式访问（cfg.library.paths / cfg.server.port）。"""
    raw: Dict[str, Any] = field(default_factory=dict)

    def __getattr__(self, name: str) -> Any:
        # 只代理已知的一级配置段，避免把拼写错误伪装成属性错误
        if name in self.raw:
            return _Section(self.raw[name])
        raise AttributeError(f"未知配置项: {name}")

    def section(self, name: str) -> Dict[str, Any]:
        return self.raw.get(name, {})


class _Section:
    """轻量只读包装，让 cfg.server.port 可用，同时保持 dict 语义。"""
    def __init__(self, data: Dict[str, Any]):
        object.__setattr__(self, "_data", data)

    def __getattr__(self, name: str) -> Any:
        data = object.__getattribute__(self, "_data")
        if name in data:
            v = data[name]
            return _Section(v) if isinstance(v, dict) else v
        raise AttributeError(f"配置项不存在: {name}")

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def to_dict(self) -> Dict[str, Any]:
        return deepcopy(self._data)

    def __repr__(self) -> str:  # pragma: no cover
        return f"_Section({self._data!r})"


def load_config(path: str | os.PathLike | None = None) -> Config:
    """加载配置。

    参数 path 为空时按以下顺序查找：MOVIEVAULT_CONFIG 环境变量 -> ./config.yaml。
    文件不存在时返回默认配置（便于开箱即用与单元测试）。
    """
    if path is None:
        path = os.environ.get("MOVIEVAULT_CONFIG", "config.yaml")
    path = Path(path).expanduser()
    file_cfg: Dict[str, Any] = {}
    if path.exists():
        if yaml is None:
            raise ConfigError("读取 config.yaml 需要 PyYAML，请先 pip install -r requirements.txt")
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            raise ConfigError(f"配置文件解析失败: {path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise ConfigError(f"配置文件顶层必须是映射: {path}")
        file_cfg = loaded
    merged = _deep_merge(DEFAULTS, _interp(file_cfg))
    _apply_env(merged)
    cfg = Config(merged)
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    """校验关键配置，尽早给出可读错误。"""
    s = cfg.section("server")
    port = s.get("port")
    if not isinstance(port, int) or not (1 <= port <= 65535):
        raise ConfigError(f"server.port 非法: {port!r}")
    sch = cfg.section("scheduler")
    if sch.get("mode") not in ("interval", "cron"):
        raise ConfigError(f"scheduler.mode 必须是 interval 或 cron: {sch.get('mode')!r}")
    if sch.get("mode") == "cron":
        at = str(sch.get("cron_at", ""))
        if not re.fullmatch(r"\d{1,2}:\d{2}", at):
            raise ConfigError(f"scheduler.cron_at 应为 HH:MM: {at!r}")
        hh, mm = map(int, at.split(":"))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ConfigError(f"scheduler.cron_at 时间非法: {at!r}")
    net = cfg.section("network")
    for key in ("request_delay", "backoff_base", "circuit_cooldown", "timeout"):
        if float(net.get(key, 0)) < 0:
            raise ConfigError(f"network.{key} 不能为负数")
    douban = cfg.section("douban")
    if douban.get("enabled") and not str(douban.get("user_id", "")).strip():
        raise ConfigError("douban.enabled=true 时必须配置 douban.user_id")
    auth = cfg.section("auth")
    if float(auth.get("session_days", 7)) <= 0:
        raise ConfigError("auth.session_days 必须大于 0")
    if int(auth.get("max_failed_attempts", 5)) < 1:
        raise ConfigError("auth.max_failed_attempts 必须 >= 1")
    if float(auth.get("lockout_seconds", 300)) < 0:
        raise ConfigError("auth.lockout_seconds 不能为负数")
    net_int = cfg.section("network")
    if int(net_int.get("poster_workers", 4)) < 1:
        raise ConfigError("network.poster_workers 必须 >= 1")
    if int(net_int.get("circuit_threshold", 3)) < 1:
        raise ConfigError("network.circuit_threshold 必须 >= 1")
    if int(net_int.get("retries", 3)) < 1:
        raise ConfigError("network.retries 必须 >= 1")
    logging_cfg = cfg.section("logging")
    if str(logging_cfg.get("level", "INFO")).upper() not in LOG_LEVELS:
        raise ConfigError(f"logging.level 非法: {logging_cfg.get('level')!r}")
    # 手动条目合法性：合成 ID 不得与豆瓣数字 ID 冲突，且不能重复
    manual = douban.get("manual_entries") or {}
    seen_ids = set()
    for key, entry in manual.items():
        if not isinstance(entry, dict):
            raise ConfigError(f"douban.manual_entries[{key!r}] 必须是映射")
        sid = str(entry.get("subject_id") or "")
        if not MANUAL_ID_RE.fullmatch(sid) or sid.isdigit():
            raise ConfigError(
                f"douban.manual_entries[{key!r}].subject_id 非法: {sid!r}"
                "（须为 1-64 位字母/数字/下划线/连字符，且不能是纯数字豆瓣 ID）"
            )
        if sid in seen_ids:
            raise ConfigError(f"douban.manual_entries 存在重复 subject_id: {sid}")
        seen_ids.add(sid)
    for key, value in (douban.get("poster_overrides") or {}).items():
        if not MANUAL_ID_RE.fullmatch(str(key)):
            raise ConfigError(f"douban.poster_overrides 键非法: {key!r}")
        if not str(value or "").strip():
            raise ConfigError(f"douban.poster_overrides[{key!r}] 不能为空")
