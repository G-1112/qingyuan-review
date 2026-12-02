"""清源审校 · FastAPI 应用入口。

本地开发：uvicorn api.main:app --port 8000
公网部署：PUBLIC_DEPLOY=1（强制离线保险丝）+ REVIEW_ACCESS_CODE（门禁）。
"""

from __future__ import annotations

import hmac
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from api.config import ROOT_DIR, get_settings
from api.jobs import job_store
from api.ratelimit import (
    CLIENT_COOKIE,
    SlidingWindowLimiter,
    audit_log,
    client_key,
    is_client_id,
    session_claims,
)
from api.routers import router
from api.store import report_store

get_settings().validate_runtime()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用关闭时释放存储连接，避免 sqlite 后端 close() 成为死代码。"""
    yield
    report_store.close()
    job_store.close()


app = FastAPI(title="清源审校", version="1.4.0", docs_url="/api/docs", lifespan=lifespan)

# 门禁失败限流：只对「凭证错误」计数，不限制正常带 code/会话的访问
gate_fail_limiter = SlidingWindowLimiter(max_events=30, window_seconds=60)
gate_fail_global = SlidingWindowLimiter(max_events=90, window_seconds=60)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)
# 静态资源 gzip（无 SSE 长连接，整站开启安全）；哈希文件名配合不可变缓存
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.middleware("http")
async def review_gate(request: Request, call_next):
    """评审访问门禁：设置口令后，/api/* 需携带 X-Review-Code / ?code= / 会话令牌。

    豁免路径：健康检查、登录端点、元信息（不泄密）。
    注意：/api/docs 与 /api/openapi.json **不豁免**——门禁开启时 API Schema
    属受保护信息，防止公网探测端点结构（安全评审 R-S-01）。
    """
    s = get_settings()
    path = request.url.path
    if s.gate_enabled and path.startswith("/api/"):
        exempt = {"/api/health", "/api/meta", "/api/login"}
        if path not in exempt:
            code = (
                request.headers.get("x-review-code")
                or request.query_params.get("code")
                or ""
            )
            session = request.headers.get("x-review-session") or ""
            # 恒时比较，避免口令逐字节比较的时序侧信道（R-S-04）
            code_user = ""
            code_role = ""
            for name, record in s.review_users.items():
                if code and hmac.compare_digest(code.encode("utf-8"), str(record["code"]).encode("utf-8")):
                    code_user, code_role = name, str(record.get("role", "reviewer"))
                    break
            claims = session_claims(session) if session else None
            ok_code = bool(code_user)
            ok_session = claims is not None
            if not (ok_code or ok_session):
                # 失败限流：按浏览器 cookie 区分用户（共享代理 IP 下不互相拖累），
                # 没有 cookie 时退回 TCP 对端；全局桶兜底防轮换 cookie。
                key = client_key(request)
                if not gate_fail_global.allow("global") or not gate_fail_limiter.allow(key):
                    return JSONResponse(
                        status_code=429,
                        content={"detail": "凭证尝试过于频繁，请 1 分钟后再试"},
                    )
                audit_log("gate_denied", client=key, path=path)
                return JSONResponse(
                    status_code=401,
                    content={"detail": "需要评审访问凭证（X-Review-Code 或登录会话）"},
                )
            request.state.user = (
                {"username": "", "role": code_role}
                if ok_code
                else claims
            )
    return await call_next(request)


@app.middleware("http")
async def asset_cache_headers(request: Request, call_next):
    """静态资源缓存策略（R-P-01）：哈希文件名 → 不可变长缓存。"""
    response = await call_next(request)
    if request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """安全响应头（R-S-05）：防 MIME 嗅探、点击劫持、Referer 泄密与 API 缓存。"""
    started = time.perf_counter()
    # 先确定本次请求的客户端 id（首次请求也要可用于报告归属），再处理响应
    cid = request.cookies.get(CLIENT_COOKIE, "")
    if not is_client_id(cid):
        cid = uuid.uuid4().hex
    request.state.client_id = cid
    response = await call_next(request)
    # 给每个浏览器发一个不可猜的客户端 id，作为限流键与报告归属；攻击者可清 cookie，
    # 但全局桶仍会兜底，无法退回无限额。
    if not request.url.path.startswith("/assets/") and not is_client_id(
        request.cookies.get(CLIENT_COOKIE)
    ):
        response.set_cookie(
            CLIENT_COOKIE,
            cid,
            max_age=86400,
            path="/",
            httponly=True,
            samesite="lax",
            secure=request.headers.get("x-forwarded-proto", "").lower() == "https",
        )
    h = response.headers
    h.setdefault("X-Request-ID", uuid.uuid4().hex[:12])
    h.setdefault("X-Process-Time-Ms", f"{(time.perf_counter() - started) * 1000:.1f}")
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    h.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; base-uri 'self'; form-action 'self'; "
        "frame-ancestors 'none'",
    )
    if request.url.path.startswith("/api/"):
        # 审校报告与依据属业务数据，禁止浏览器/代理缓存
        h.setdefault("Cache-Control", "no-store")
    if request.headers.get("x-forwarded-proto", "").lower() == "https":
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


app.include_router(router)


# ---- 前端静态托管（构建产物存在时，单端口同时服务 UI 与 API） ----

_site_dir = ROOT_DIR / "web" / "site"


@app.get("/")
async def index():
    if (_site_dir / "index.html").is_file():
        # index.html 不缓存：新版本发布后浏览器立即生效（R-P-02）
        return FileResponse(
            _site_dir / "index.html",
            headers={"Cache-Control": "no-cache"},
        )
    return {
        "app": "清源审校 · 可溯源智能审校 Agent",
        "hint": "前端构建产物缺失：cd web && npm install && npm run build",
    }


if _site_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=_site_dir / "assets"), name="assets")

