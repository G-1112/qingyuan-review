"""同步审校端点（保留为默认链路，前端仍走这里）。"""

from __future__ import annotations

import re

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from api.config import get_settings
from api.llm.client import LLMBudgetExceeded
from api.parsers.document import SUPPORTED_SUFFIXES
from api.ratelimit import audit_log
from api.store import report_store

from .deps import (
    _allow,
    _client_key,
    _owner_key,
    analyze_global,
    analyze_limiter,
    pipeline,
    read_upload,
)

router = APIRouter()


@router.post("/analyze_sample")
async def analyze_sample(request: Request, body: dict) -> dict:
    """按样例 id 发起审校（与文件上传走同一条管线）。"""
    sample_id = str(body.get("sample_id", ""))
    if not re.fullmatch(r"S[\w\-]+", sample_id):
        raise HTTPException(status_code=400, detail="非法样例 id")
    path = get_settings().upload_dir_abs.parent / "samples" / f"{sample_id}.txt"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="样例不存在")
    if not _allow(analyze_limiter, analyze_global, _client_key(request)):
        audit_log("analyze_rejected", client=_client_key(request), reason="rate_limited")
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试（12 次/分钟）")
    try:
        report = await pipeline.analyze(path.name, path.read_bytes(), use_cache=False)
    except LLMBudgetExceeded:
        raise HTTPException(
            status_code=503,
            detail="LLM 日配额已用尽，请稍后重试；离线规则引擎仍可用",
        ) from None
    report_store.save(report, _owner_key(request))
    return {"report_id": report.report_id, "stats": report.stats}


@router.post("/analyze")
async def analyze(request: Request, file: UploadFile = File(...)) -> dict:
    s = get_settings()
    if not _allow(analyze_limiter, analyze_global, _client_key(request)):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试（12 次/分钟）")

    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > s.max_upload_bytes:
        audit_log("analyze_rejected", client=_client_key(request), reason="too_large_declared")
        raise HTTPException(status_code=413, detail="文件超过大小上限")

    filename = file.filename or ""
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if suffix not in SUPPORTED_SUFFIXES:
        audit_log("analyze_rejected", client=_client_key(request), reason="bad_type", detail=suffix)
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {suffix or '未知'}，支持：{sorted(SUPPORTED_SUFFIXES)}",
        )
    raw = await read_upload(file, s.max_upload_bytes)
    try:
        report = await pipeline.analyze(filename, raw)
    except LLMBudgetExceeded:
        raise HTTPException(
            status_code=503,
            detail="LLM 日配额已用尽，请稍后重试；离线规则引擎仍可用",
        ) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        audit_log("analyze_error", client=_client_key(request), error=str(e)[:120])
        raise HTTPException(status_code=500, detail="审校失败，请稍后重试") from e
    report_store.save(report, _owner_key(request))
    return {"report_id": report.report_id, "stats": report.stats}


@router.post("/analyze_async", status_code=202)
async def analyze_async(request: Request, file: UploadFile = File(...)) -> dict:
    """异步审校：立即返回 job_id，前端轮询 /api/jobs/{id} 获取进度与报告。

    同步 /api/analyze 保持不变，作为兼容与降级路径。
    """
    from api.jobs import job_store

    s = get_settings()
    owner = _owner_key(request)
    if not _allow(analyze_limiter, analyze_global, owner):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试（12 次/分钟）")
    if job_store.active_count(owner) >= 2 or job_store.active_count() >= 4:
        raise HTTPException(status_code=429, detail="后台任务过多，请等待当前任务完成")
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > s.max_upload_bytes:
        raise HTTPException(status_code=413, detail="文件超过大小上限")
    filename = file.filename or ""
    suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if suffix not in SUPPORTED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {suffix or '未知'}，支持：{sorted(SUPPORTED_SUFFIXES)}",
        )
    raw = await read_upload(file, s.max_upload_bytes)
    job = job_store.create(owner, filename)
    job_store.start(job, pipeline, raw)
    return {"job_id": job.job_id, "status": job.status, "progress": job.progress}


@router.post("/analyze_sample_async", status_code=202)
async def analyze_sample_async(request: Request, body: dict) -> dict:
    from api.jobs import job_store

    sample_id = str(body.get("sample_id", ""))
    if not re.fullmatch(r"S[\w\-]+", sample_id):
        raise HTTPException(status_code=400, detail="非法样例 id")
    path = get_settings().upload_dir_abs.parent / "samples" / f"{sample_id}.txt"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="样例不存在")
    if not _allow(analyze_limiter, analyze_global, _client_key(request)):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试（12 次/分钟）")
    owner = _owner_key(request)
    if job_store.active_count(owner) >= 2 or job_store.active_count() >= 4:
        raise HTTPException(status_code=429, detail="后台任务过多，请等待当前任务完成")
    job = job_store.create(owner, path.name)
    job_store.start(job, pipeline, path.read_bytes(), use_cache=False)
    return {"job_id": job.job_id, "status": job.status, "progress": job.progress}


@router.get("/jobs/{job_id}")
async def job_status(job_id: str, request: Request) -> dict:
    from api.jobs import job_store

    job = job_store.get(job_id, _owner_key(request))
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")
    return job.public()


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request):
    """SSE 进度推送；浏览器用 fetch 流读取（可带会话头），不支持时回退轮询。"""
    import asyncio
    import json

    from api.jobs import job_store

    owner = _owner_key(request)
    if job_store.get(job_id, owner) is None:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")

    async def generate():
        last = ""
        for _ in range(900):
            job = job_store.get(job_id, owner)
            if job is None:
                yield 'data: {"status":"error","error":"任务不存在"}\n\n'
                return
            payload = json.dumps(job.public(), ensure_ascii=False)
            if payload != last:
                last = payload
                yield f"data: {payload}\n\n"
            if job.status in {"done", "partial", "error", "cancelled"}:
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/jobs/{job_id}/cancel")
async def job_cancel(job_id: str, request: Request) -> dict:
    from api.jobs import job_store

    job = job_store.get(job_id, _owner_key(request))
    if job is None:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")
    job_store.cancel(job)
    return {"job_id": job_id, "status": "cancelled"}


@router.post("/analyze_batch")
async def analyze_batch(
    request: Request,
    files: list[UploadFile] = File(...),
) -> dict:
    """服务端批量审校：一次请求最多 5 个文件，顺序处理，返回逐文件结果。

    前端仍保留原逐文件批量（可显示逐项状态）；此端点供 API/脚本使用。
    """
    s = get_settings()
    if len(files) == 0:
        raise HTTPException(status_code=400, detail="请至少上传一个文件")
    if len(files) > 5:
        raise HTTPException(status_code=400, detail="一次最多 5 个文件")
    # 批量按文件数计配额，避免“一次请求 5 个文件只算 1 次”被用来放大成本
    key = _client_key(request)
    if not all(_allow(analyze_limiter, analyze_global, key) for _ in files):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试（12 次/分钟）")

    max_batch_bytes = min(20 * 1024 * 1024, s.max_upload_bytes * 2)
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    # multipart 有边界开销，留 1MB 余量；在读取前就拒绝，避免 5×10MB 先驻留内存
    if declared > max_batch_bytes + 1024 * 1024:
        raise HTTPException(status_code=413, detail="批量文件总大小超限（≤20MB）")

    results: list[dict] = []
    total_bytes = 0
    for file in files:
        filename = file.filename or ""
        suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
        if suffix not in SUPPORTED_SUFFIXES:
            results.append(
                {"filename": filename, "status": "error", "error": f"不支持的文件类型 {suffix}"}
            )
            continue
        try:
            raw = await read_upload(file, s.max_upload_bytes)
            total_bytes += len(raw)
            if total_bytes > max_batch_bytes:
                raise HTTPException(status_code=413, detail="批量文件总大小超限（≤20MB）")
            report = await pipeline.analyze(filename, raw)
            report_store.save(report, _owner_key(request))
            results.append(
                {
                    "filename": filename,
                    "status": "done",
                    "report_id": report.report_id,
                    "stats": report.stats,
                }
            )
        except HTTPException as e:
            results.append({"filename": filename, "status": "error", "error": str(e.detail)})
        except LLMBudgetExceeded:
            results.append(
                {
                    "filename": filename,
                    "status": "error",
                    "error": "LLM 日配额已用尽；可稍后重试或改用离线模式",
                }
            )
        except Exception:  # noqa: BLE001
            results.append(
                {"filename": filename, "status": "error", "error": "审校失败，请稍后重试"}
            )
    return {"results": results}


@router.post("/analyze_batch_async", status_code=202)
async def analyze_batch_async(
    request: Request,
    files: list[UploadFile] = File(...),
) -> dict:
    """异步批量：一个 job 内逐文件审校，前端轮询 items 获得逐项进度。"""
    from api.jobs import job_store

    s = get_settings()
    if not 1 <= len(files) <= 5:
        raise HTTPException(status_code=400, detail="一次需要 1–5 个文件")
    rate_key = _client_key(request)
    owner = _owner_key(request)
    if not all(_allow(analyze_limiter, analyze_global, rate_key) for _ in files):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试（12 次/分钟）")
    if job_store.active_count(owner) >= 2 or job_store.active_count() >= 4:
        raise HTTPException(status_code=429, detail="后台任务过多，请等待当前任务完成")
    max_batch_bytes = min(20 * 1024 * 1024, s.max_upload_bytes * 2)
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > max_batch_bytes + 1024 * 1024:
        raise HTTPException(status_code=413, detail="批量文件总大小超限（≤20MB）")

    pairs: list[tuple[str, bytes]] = []
    total = 0
    for file in files:
        filename = file.filename or ""
        suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
        if suffix not in SUPPORTED_SUFFIXES:
            raise HTTPException(status_code=400, detail=f"不支持的文件类型 {suffix or '未知'}")
        raw = await read_upload(file, s.max_upload_bytes)
        total += len(raw)
        if total > max_batch_bytes:
            raise HTTPException(status_code=413, detail="批量文件总大小超限（≤20MB）")
        pairs.append((filename, raw))

    job = job_store.create(owner, f"批量 {len(pairs)} 个文件")
    job_store.start_batch(job, pipeline, pairs)
    return {"job_id": job.job_id, "status": job.status, "items": job.items}
