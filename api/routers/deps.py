"""路由共享依赖：pipeline、限流器、上传读取与客户端键。"""

from __future__ import annotations

from fastapi import HTTPException, Request, UploadFile

from api.pipeline import ReviewPipeline
from api.ratelimit import (
    SlidingWindowLimiter,
    client_key,
)

pipeline = ReviewPipeline()
retriever = pipeline.retriever

analyze_limiter = SlidingWindowLimiter(max_events=12, window_seconds=60)
login_limiter = SlidingWindowLimiter(max_events=20, window_seconds=60)
chat_limiter = SlidingWindowLimiter(max_events=20, window_seconds=60)
analyze_global = SlidingWindowLimiter(max_events=40, window_seconds=60)
login_global = SlidingWindowLimiter(max_events=40, window_seconds=60)
chat_global = SlidingWindowLimiter(max_events=40, window_seconds=60)


def _client_key(request: Request) -> str:
    return client_key(request)


def _owner_key(request: Request) -> str:
    """报告/任务归属：登录用户按用户名；code 直连按浏览器 cookie。"""
    claims = getattr(request.state, "user", None) or {}
    username = str(claims.get("username") or "")
    return f"u:{username}" if username else _client_key(request)


def _allow(
    limiter: SlidingWindowLimiter,
    global_limiter: SlidingWindowLimiter,
    key: str,
) -> bool:
    """先过全局桶，再记 per-key；全局桶拒绝时不消耗 per-key 配额。"""
    if not global_limiter.allow("global"):
        return False
    return limiter.allow(key)


async def read_upload(file: UploadFile, max_bytes: int) -> bytes:
    """分块读取并累计校验，超限立即中断，不把超大文件完整驻留内存。"""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="文件超过大小上限")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(status_code=400, detail="文件为空")
    return raw
