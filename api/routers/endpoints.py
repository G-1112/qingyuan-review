"""业务路由聚合入口（拆分后只做 include，保持 /api 前缀与旧导入兼容）。"""

from __future__ import annotations

from fastapi import APIRouter

from . import analyze, auth, meta, report_api
from .deps import (  # re-export：测试与旧代码从 endpoints 导入
    _allow,
    _client_key,
    _owner_key,
    analyze_global,
    analyze_limiter,
    chat_global,
    chat_limiter,
    login_global,
    login_limiter,
    pipeline,
    retriever,
)

router = APIRouter(prefix="/api")
router.include_router(meta.router)
router.include_router(auth.router)
router.include_router(analyze.router)
router.include_router(report_api.router)

__all__ = [
    "router",
    "_allow",
    "_client_key",
    "_owner_key",
    "analyze_global",
    "analyze_limiter",
    "chat_global",
    "chat_limiter",
    "login_global",
    "login_limiter",
    "pipeline",
    "retriever",
]
