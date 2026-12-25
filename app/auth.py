"""访问鉴权：预设密码登录 + HMAC 签名会话 Cookie + 失败限速。

设计目标（"基本安全"）：
- 配置 ``auth.password`` 后，除登录页/登录接口/健康检查/通知钩子外全部端点
  都要求已登录会话（HttpOnly + SameSite=Lax Cookie）。
- 会话令牌自带过期时间，用密码派生密钥做 HMAC-SHA256 签名，服务端无状态；
  修改密码后所有旧会话自动失效。
- 登录失败按来源 IP 计数，连续失败达到阈值后临时锁定，抵御在线爆破。
- 密码比较与会话校验均使用常量时间比较。
"""
from __future__ import annotations

import hashlib
import hmac
import threading
import time
from typing import Callable, Dict, Optional, Tuple

from .config import Config

COOKIE_NAME = "mv_session"
_TOKEN_VERSION = "v1"
# 限速表内存上限：防止大量随机来源 IP 造成无界增长
_MAX_THROTTLE_ENTRIES = 4096


def _sign(key: bytes, message: str) -> str:
    return hmac.new(key, f"{_TOKEN_VERSION}:{message}".encode("utf-8"), hashlib.sha256).hexdigest()


class LoginThrottle:
    """按 IP 的登录失败限速：连续失败达到阈值后锁定一段时间。"""

    def __init__(self, max_attempts: int = 5, lockout_seconds: float = 300.0,
                 clock: Callable[[], float] = time.time):
        self.max_attempts = max(1, int(max_attempts))
        self.lockout_seconds = max(0.0, float(lockout_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        # ip -> (连续失败次数, 记录过期/锁定截止时间戳, 是否处于锁定期)
        self._failures: Dict[str, Tuple[int, float, bool]] = {}

    def _prune(self, now: float) -> None:
        """清理过期条目，并在超限时淘汰最早条目（需在 _lock 内调用）。"""
        expired = [ip for ip, (_, until, _) in self._failures.items() if until <= now]
        for ip in expired:
            self._failures.pop(ip, None)
        while len(self._failures) > _MAX_THROTTLE_ENTRIES:
            oldest = next(iter(self._failures))
            self._failures.pop(oldest, None)

    def retry_after(self, ip: str) -> float:
        """该 IP 还需等待的锁定秒数；0 表示可以尝试登录。"""
        now = self._clock()
        with self._lock:
            self._prune(now)
            _, locked_until, locked = self._failures.get(ip, (0, 0.0, False))
            if locked and locked_until > now:
                return locked_until - now
            return 0.0

    def record_failure(self, ip: str) -> float:
        """记录一次失败，返回锁定剩余秒数（0 表示尚未锁定）。"""
        now = self._clock()
        with self._lock:
            self._prune(now)
            fails, _, locked = self._failures.get(ip, (0, 0.0, False))
            if locked:
                fails = 0
            fails += 1
            locked = fails >= self.max_attempts
            if locked:
                fails = 0
            # 每次失败刷新记录有效期：未达阈值时仅计数，不锁定；静默 lockout_seconds 后自动过期
            self._failures[ip] = (fails, now + self.lockout_seconds, locked)
            self._prune(now)
            return self.lockout_seconds if locked else 0.0

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


class AuthManager:
    """预设密码与会话管理（配置见 auth 段）。"""

    def __init__(self, cfg: Config, clock: Callable[[], float] = time.time):
        section = cfg.section("auth")
        self.password = str(section.get("password", "") or "")
        self.session_seconds = max(60, int(float(section.get("session_days", 7) or 7) * 86400))
        self.cookie_secure = bool(section.get("cookie_secure", False))
        self._clock = clock
        self.throttle = LoginThrottle(
            int(section.get("max_failed_attempts", 5) or 5),
            float(section.get("lockout_seconds", 300) or 300),
            clock,
        )
        # 密钥由密码派生：改密码后旧会话立即失效
        self._key = (
            hashlib.sha256(b"movievault-auth-v1:" + self.password.encode("utf-8")).digest()
            if self.password else b""
        )

    @property
    def enabled(self) -> bool:
        return bool(self.password)

    def check_password(self, provided: str) -> bool:
        if not self.enabled:
            return True
        return hmac.compare_digest(provided.encode("utf-8"), self.password.encode("utf-8"))

    def issue_token(self) -> str:
        """生成 `过期时间戳.HMAC 签名` 形式的会话令牌。"""
        exp = int(self._clock() + self.session_seconds)
        return f"{exp}.{_sign(self._key, str(exp))}"

    def verify_token(self, token: str) -> bool:
        if not self.enabled or not token or "." not in token:
            return False
        exp_s, sig = token.split(".", 1)
        try:
            exp = int(exp_s)
        except ValueError:
            return False
        if exp < int(self._clock()):
            return False
        return hmac.compare_digest(sig, _sign(self._key, exp_s))

    def cookie_header(self, token: Optional[str] = None) -> str:
        """生成 Set-Cookie 值；token 为 None 表示清除会话。"""
        parts = [f"{COOKIE_NAME}={token or ''}", "Path=/", "HttpOnly", "SameSite=Lax"]
        parts.append(f"Max-Age={self.session_seconds if token else 0}")
        if self.cookie_secure:
            parts.append("Secure")
        return "; ".join(parts)

    @staticmethod
    def parse_cookies(header: str) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for chunk in (header or "").split(";"):
            if "=" not in chunk:
                continue
            key, val = chunk.split("=", 1)
            key = key.strip()
            if key and key not in out:
                out[key] = val.strip()
        return out

    def token_from_header(self, cookie_header: str) -> str:
        return self.parse_cookies(cookie_header).get(COOKIE_NAME, "")

    def is_authenticated(self, cookie_header: str) -> bool:
        if not self.enabled:
            return True
        return self.verify_token(self.token_from_header(cookie_header))

    @property
    def login_required(self) -> bool:
        return self.enabled
