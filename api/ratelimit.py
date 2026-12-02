"""简易滑动窗口限流（进程级，单机演示够用）、HMAC 会话令牌与安全审计日志。"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time

from api.config import get_settings

# 客户端标识 cookie：用于把限流键从「共享代理 IP」拆到「单个浏览器」。
# 攻击者可清 cookie，但全局桶仍会兜底，因此不会退回无限额状态。
CLIENT_COOKIE = "qy_client"
_CLIENT_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def is_client_id(value: str | None) -> bool:
    return bool(value) and bool(_CLIENT_ID_RE.fullmatch(value or ""))


def client_key(request) -> str:  # noqa: ANN001 — 避免为限流引入 FastAPI 依赖
    """优先用浏览器 cookie 区分用户；没有 cookie 时退回 TCP 对端。"""
    cid = ""
    try:
        # 中间件在 call_next 之前就把新 id 放进 request.state，
        # 这样“第一次请求”也能用同一个 id 作为报告归属，不必等响应 Set-Cookie。
        cid = getattr(request.state, "client_id", "") or request.cookies.get(CLIENT_COOKIE, "")
    except Exception:  # noqa: BLE001
        cid = ""
    if is_client_id(cid):
        return f"c:{cid}"
    host = request.client.host if getattr(request, "client", None) else "unknown"
    return f"ip:{host}"


def audit_log(event: str, **fields) -> None:
    """结构化安全审计日志（stdout 单行 JSON，便于平台采集；不落敏感内容）。

    事件：gate_denied / login_ok / login_failed / analyze_rejected。
    """
    record = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "event": event, **fields}
    try:
        print(json.dumps(record, ensure_ascii=False), flush=True)
    except Exception:  # noqa: BLE001 — 日志失败不影响业务
        pass


class SlidingWindowLimiter:
    def __init__(self, max_events: int, window_seconds: float) -> None:
        self.max_events = max_events
        self.window = window_seconds
        self._events: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window
        # 防止轮换 cookie 让 key 无限增长：超过 1000 个 key 时清理已过期桶
        if len(self._events) > 1000:
            self._events = {
                k: v for k, v in self._events.items() if v and v[-1] >= cutoff
            }
        bucket = self._events.setdefault(key, [])
        while bucket and bucket[0] < cutoff:
            bucket.pop(0)
        if len(bucket) >= self.max_events:
            return False
        bucket.append(now)
        return True


def _sign(payload: str) -> str:
    s = get_settings()
    return hmac.new(s.session_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_session_token(username: str, role: str = "reviewer") -> tuple[str, int]:
    """签发可过期、不可伪造的会话令牌；subject 含用户与角色。"""
    s = get_settings()
    ttl = s.review_session_ttl
    exp = int(time.time()) + ttl
    subject = f"{username}|{role}"
    payload = f"{subject}.{exp}"
    return f"{payload}.{_sign(payload)}", ttl


def session_claims(token: str) -> dict | None:
    """校验令牌并返回 {username, role}；非法/过期返回 None。"""
    try:
        subject, exp_str, sig = token.rsplit(".", 2)
        payload = f"{subject}.{exp_str}"
        expect = _sign(payload)
        if not hmac.compare_digest(sig, expect):
            return None
        if int(exp_str) <= time.time():
            return None
        username, _, role = subject.partition("|")
        if not username:
            return None
        return {"username": username, "role": role or "reviewer"}
    except Exception:  # noqa: BLE001
        return None


def verify_session_token(token: str) -> bool:
    return session_claims(token) is not None
