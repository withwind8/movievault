"""登录鉴权模块测试（密码校验、会话令牌、Cookie 属性、失败限速）。"""
from __future__ import annotations

from app.auth import _MAX_THROTTLE_ENTRIES, COOKIE_NAME, AuthManager, LoginThrottle
from app.config import Config


class FakeClock:
    def __init__(self, t: float = 1_700_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def make_auth(password: str = "s3cret", **kwargs) -> AuthManager:
    section = {"password": password, "session_days": 7}
    section.update(kwargs)
    return AuthManager(Config({"auth": section}))


def test_disabled_when_no_password():
    auth = make_auth("")
    assert auth.enabled is False
    assert auth.check_password("anything") is True
    assert auth.is_authenticated("") is True
    assert auth.issue_token()  # 仍可生成，但不校验


def test_check_password_constant_time_compare():
    auth = make_auth("s3cret")
    assert auth.enabled is True
    assert auth.check_password("s3cret") is True
    assert auth.check_password("wrong") is False
    assert auth.check_password("") is False
    assert auth.check_password("S3CRET") is False


def test_token_lifecycle_and_expiry():
    clock = FakeClock()
    auth = AuthManager(Config({"auth": {"password": "pw", "session_days": 1}}), clock=clock)
    token = auth.issue_token()
    assert auth.verify_token(token) is True
    assert auth.is_authenticated(f"foo=bar; {COOKIE_NAME}={token}") is True
    # 篡改签名/过期时间都应失败
    exp, sig = token.split(".", 1)
    assert auth.verify_token(f"{exp}.{'0' * len(sig)}") is False
    assert auth.verify_token(f"{int(exp) + 1}.{sig}") is False
    assert auth.verify_token("not-a-token") is False
    assert auth.verify_token("abc.def") is False
    # 过期
    clock.advance(86401)
    assert auth.verify_token(token) is False
    assert auth.is_authenticated(f"{COOKIE_NAME}={token}") is False


def test_changing_password_invalidates_old_tokens():
    clock = FakeClock()
    old = AuthManager(Config({"auth": {"password": "old"}}), clock=clock)
    token = old.issue_token()
    new = AuthManager(Config({"auth": {"password": "new"}}), clock=clock)
    assert new.verify_token(token) is False


def test_cookie_header_attributes():
    auth = make_auth("pw", session_days=2, cookie_secure=False)
    header = auth.cookie_header(auth.issue_token())
    assert header.startswith(f"{COOKIE_NAME}=")
    assert "HttpOnly" in header
    assert "SameSite=Lax" in header
    assert "Path=/" in header
    assert "Max-Age=172800" in header
    assert "Secure" not in header
    cleared = auth.cookie_header(None)
    assert "Max-Age=0" in cleared
    assert cleared.startswith(f"{COOKIE_NAME}=;")
    secure = make_auth("pw", cookie_secure=True).cookie_header("t")
    assert "Secure" in secure


def test_parse_cookies_handles_malformed_and_duplicates():
    parsed = AuthManager.parse_cookies(f"a=1; {COOKIE_NAME}=tok; bad; a=2;")
    assert parsed["a"] == "1"
    assert parsed[COOKIE_NAME] == "tok"
    assert AuthManager.parse_cookies("") == {}


def test_throttle_locks_after_repeated_failures():
    clock = FakeClock()
    th = LoginThrottle(max_attempts=3, lockout_seconds=60, clock=clock)
    ip = "10.0.0.5"
    assert th.retry_after(ip) == 0
    assert th.record_failure(ip) == 0
    assert th.record_failure(ip) == 0
    locked = th.record_failure(ip)  # 第 3 次触发锁定
    assert 59 <= locked <= 60
    assert th.retry_after(ip) > 0
    # 锁定期间不会继续累加
    clock.advance(30)
    assert 29 <= th.retry_after(ip) <= 30
    # 锁过期后可重新尝试
    clock.advance(31)
    assert th.retry_after(ip) == 0
    assert th.record_failure(ip) == 0  # 重新从 1 开始计数


def test_throttle_success_clears_failures_and_isolation():
    clock = FakeClock()
    th = LoginThrottle(max_attempts=2, lockout_seconds=30, clock=clock)
    th.record_failure("a")
    th.record_success("a")
    assert th.record_failure("a") == 0  # 清零后重新计数，尚未锁定
    th.record_failure("b")
    assert th.retry_after("b") == 0  # 另一个 IP 不受影响
    th.reset()
    assert th.retry_after("a") == 0


def test_manager_throttle_uses_clock():
    clock = FakeClock()
    auth = AuthManager(Config({"auth": {"password": "pw", "max_failed_attempts": 2,
                                         "lockout_seconds": 10}}), clock=clock)
    assert auth.throttle.retry_after("1.1.1.1") == 0
    auth.throttle.record_failure("1.1.1.1")
    assert auth.throttle.record_failure("1.1.1.1") > 0
    clock.advance(11)
    assert auth.throttle.retry_after("1.1.1.1") == 0


def test_throttle_bounds_memory():
    clock = FakeClock()
    th = LoginThrottle(max_attempts=3, lockout_seconds=60, clock=clock)
    for i in range(_MAX_THROTTLE_ENTRIES + 25):
        th.record_failure(f"10.0.{i // 250}.{i % 250}")
    assert len(th._failures) <= _MAX_THROTTLE_ENTRIES
    clock.advance(61)
    assert th.retry_after("10.0.0.0") == 0
    assert th._failures == {}  # 过期条目被清理
