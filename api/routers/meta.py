"""元信息、样例、语料与依据核对端点。"""

from __future__ import annotations

import re
import time

from fastapi import APIRouter, HTTPException, Query, Request

from api.cache import report_cache
from api.config import get_settings
from api.evidence import get_evidence
from api.jobs import job_store
from api.llm.client import LLMClient
from api.retrieval.tfidf import load_corpus
from api.rules.engine import load_lexicon
from api.schemas import CorpusSearchResponse, MetaResponse

from .deps import pipeline, retriever

router = APIRouter()


@router.get("/samples")
async def list_samples() -> dict:
    samples_dir = get_settings().upload_dir_abs.parent / "samples"
    out = []
    if samples_dir.is_dir():
        for p in sorted(samples_dir.glob("*.txt")):
            if not re.fullmatch(r"S[\w\-]+\.txt", p.name):
                continue
            out.append({"id": p.stem, "filename": p.name, "size": p.stat().st_size})
    return {"samples": out}


@router.get("/meta", response_model=MetaResponse)
async def meta() -> MetaResponse:
    s = get_settings()
    return MetaResponse(
        app="清源审校",
        version="1.4.0",
        llm_mode=pipeline.llm_mode(),
        llm_model=s.llm_model if pipeline.llm_mode() == "llm" else "offline",
        gate_enabled=s.gate_enabled,
        corpus_size=len(load_corpus()),
        lexicon_size=len(load_lexicon()[0]),
        async_jobs=True,
        cache_stats=report_cache.metrics(),
        job_stats=job_store.metrics(),
        budget_stats=LLMClient.budget_metrics(),
    )


@router.get("/evidence/{kind}/{evidence_id}")
async def evidence_detail(kind: str, evidence_id: str) -> dict:
    record = get_evidence(kind, evidence_id)
    if record is None:
        raise HTTPException(status_code=404, detail="依据记录不存在")
    return record


@router.get("/corpus/search", response_model=CorpusSearchResponse)
async def corpus_search(
    q: str = Query(min_length=1, max_length=120),
    top_k: int = Query(default=5, ge=1, le=10),
) -> CorpusSearchResponse:
    return CorpusSearchResponse(query=q, results=retriever.search(q, top_k=top_k))


@router.get("/admin/metrics")
async def admin_metrics(request: Request) -> dict:
    claims = getattr(request.state, "user", None) or {}
    if claims.get("role") != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return {"cache": report_cache.metrics(), "jobs": job_store.metrics()}


@router.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "llm_mode": pipeline.llm_mode(),
    }
