"""报告读取、导出、修订稿与问答端点。"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from api.llm.chat import ReviewChat
from api.llm.client import LLMBudgetExceeded
from api.report import export_docx, export_markdown, revised_docx
from api.revise import build_revised
from api.store import report_store

from .deps import _allow, _client_key, _owner_key, chat_global, chat_limiter, pipeline, retriever

router = APIRouter()

DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _content_disposition(filename: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(filename)}"


def _get_report(report_id: str, request: Request):
    report = report_store.get(report_id, _owner_key(request))
    if report is None:
        # 不区分"不存在"与"归属不符"，避免报告 ID 枚举；但文案要同时覆盖两种真实原因，
        # 否则清过 cookie 的用户会误以为报告真的没了。
        raise HTTPException(
            status_code=404,
            detail="报告不可用：可能已过期，或当前账号无权访问（请用原账号登录）",
        )
    return report


@router.get("/report/{report_id}")
async def get_report(report_id: str, request: Request) -> dict:
    return _get_report(report_id, request).model_dump()


@router.get("/report/{report_id}/export")
async def export_report(report_id: str, request: Request, fmt: str = Query(default="md")):
    report = _get_report(report_id, request)
    if fmt == "md":
        return {
            "filename": f"清源审校报告_{report.report_id}.md",
            "content": export_markdown(report),
        }
    if fmt == "docx":
        return Response(
            content=export_docx(report),
            media_type=DOCX_MEDIA,
            headers={
                "Content-Disposition": _content_disposition(
                    f"清源审校报告_{report.report_id}.docx"
                )
            },
        )
    raise HTTPException(status_code=400, detail="仅支持 md / docx 格式导出")


@router.get("/report/{report_id}/revised")
async def revised_report(
    report_id: str, request: Request, fmt: str = Query(default="json")
):
    report = _get_report(report_id, request)
    texts, applied, changes = build_revised(report.paragraphs, report.findings)
    if fmt == "docx":
        return Response(
            content=revised_docx(report.title or report.filename, texts, changes),
            media_type=DOCX_MEDIA,
            headers={
                "Content-Disposition": _content_disposition(
                    f"清源审校自动修正稿_{report.report_id}.docx"
                )
            },
        )
    return {
        "filename": f"清源审校自动修正稿_{report.report_id}.txt",
        "applied": applied,
        "auto_fixable": report.stats.auto_fixable,
        "paragraphs": texts,
        "content": "\n\n".join(texts),
    }


@router.post("/report/{report_id}/chat")
async def report_chat(report_id: str, body: dict, request: Request) -> dict:
    if not _allow(chat_limiter, chat_global, _client_key(request)):
        raise HTTPException(status_code=429, detail="提问过于频繁，请稍后再试（20 次/分钟）")
    report = _get_report(report_id, request)
    if pipeline.llm_mode() != "llm":
        raise HTTPException(status_code=400, detail="离线模式不支持问答，请配置 LLM 后使用")
    question = str(body.get("question", "")).strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    if len(question) > 300:
        raise HTTPException(status_code=400, detail="问题过长（≤300 字）")
    history = body.get("history") if isinstance(body.get("history"), list) else []
    chat = ReviewChat(pipeline.llm, retriever)  # type: ignore[arg-type]
    try:
        return await chat.ask(report, question, history)
    except LLMBudgetExceeded:
        raise HTTPException(
            status_code=503,
            detail="LLM 日配额已用尽，问答暂不可用；审校报告与规则引擎不受影响",
        ) from None
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail="问答失败，请稍后重试") from e
