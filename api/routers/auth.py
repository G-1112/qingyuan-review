"""登录与会话校验端点。"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, HTTPException, Request

from api.config import get_settings
from api.ratelimit import audit_log, issue_session_token, session_claims
from api.schemas import LoginRequest, LoginResponse

from .deps import _allow, _client_key, login_global, login_limiter

router = APIRouter()


@router.post("/login", response_model=LoginResponse)
async def login(request: Request, body: LoginRequest) -> LoginResponse:
    s = get_settings()
    users = s.review_users
    if not users:
        raise HTTPException(status_code=400, detail="未启用门禁，无需登录")
    username = body.username.strip()
    record = users.get(username)
    ok_user = record is not None
    ok_pwd = bool(record) and hmac.compare_digest(body.password.strip(), str(record["code"]))
    if not (ok_user and ok_pwd):
        # 只对失败尝试计数：正确口令永远放行，避免攻击者用错误尝试锁死登录。
        if not _allow(login_limiter, login_global, _client_key(request)):
            raise HTTPException(status_code=429, detail="尝试过于频繁，请 1 分钟后再试")
        audit_log("login_failed", client=_client_key(request), username_ok=ok_user)
        raise HTTPException(status_code=401, detail="账号或口令错误")
    assert record is not None
    token, ttl = issue_session_token(username, str(record.get("role", "reviewer")))
    audit_log("login_ok", client=_client_key(request), username=username)
    return LoginResponse(token=token, expires_in=ttl, username=username)


@router.get("/session/verify")
async def session_verify(request: Request) -> dict:
    token = request.headers.get("x-review-session", "")
    return {"valid": session_claims(token) is not None}
