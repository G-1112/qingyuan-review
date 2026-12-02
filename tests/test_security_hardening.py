"""安全加固回归：限流键、预算降级、磁盘保留、上传上限。"""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient
from starlette.requests import Request

from api.config import get_settings
from api.llm.client import LLMBudgetExceeded
from api.main import app
from api.pipeline import _report_mode, _verify_safely
from api.ratelimit import SlidingWindowLimiter, client_key, is_client_id
from api.routers.endpoints import _allow, _client_key
from api.schemas import Finding, Paragraph, Report, ReviewStats
from api.store import ReportStore

client = TestClient(app)


def _request_with(xff: str | None, cookie: str | None = None) -> Request:
    headers = []
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode()))
    if cookie is not None:
        headers.append((b"cookie", f"qy_client={cookie}".encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/health",
        "headers": headers,
        "client": ("203.0.113.5", 12345),
    }
    return Request(scope)


def test_client_key_ignores_spoofed_forwarded_for():
    # 伪造 XFF 不能改变限流键，否则每次请求都能落进新桶
    assert _client_key(_request_with("198.51.100.1")) == "ip:203.0.113.5"
    assert _client_key(_request_with(None)) == "ip:203.0.113.5"


def test_client_key_prefers_browser_cookie():
    cid = "a" * 32
    assert is_client_id(cid)
    assert not is_client_id("not-a-cookie")
    assert client_key(_request_with("198.51.100.1", cid)) == f"c:{cid}"
    # 非法 cookie 退回对端，不能被用来伪造新桶
    assert client_key(_request_with(None, "bad")) == "ip:203.0.113.5"


def test_middleware_issues_client_cookie():
    r = client.get("/")
    assert r.status_code == 200
    cid = r.cookies.get("qy_client")
    assert is_client_id(cid)


def test_global_bucket_caps_rotating_keys():
    per_key = SlidingWindowLimiter(max_events=100, window_seconds=60)
    global_bucket = SlidingWindowLimiter(max_events=2, window_seconds=60)
    assert _allow(per_key, global_bucket, "a")
    assert _allow(per_key, global_bucket, "b")
    # 轮换 per-key 也无法突破全局上限
    assert not _allow(per_key, global_bucket, "c")


def test_verify_degrades_on_budget_exhaustion():
    finding = Finding(para_idx=0, start=0, end=1, text="南", severity="A", source="rule")

    class FakeAgent:
        async def verify(self, candidates):
            raise LLMBudgetExceeded("quota")

    kept, trajectory, budget_hit = asyncio.run(_verify_safely(FakeAgent(), [finding]))
    assert kept == [finding]
    assert trajectory == []
    assert budget_hit is True


def test_report_mode_marks_degraded():
    assert _report_mode("llm", 8, 0, False) == "llm"
    assert _report_mode("llm", 0, 5, False) == "degraded"
    assert _report_mode("llm", 8, 0, True) == "degraded"
    assert _report_mode("offline", 0, 0, False) == "offline"


def _report(report_id: str) -> Report:
    return Report(
        report_id=report_id,
        filename="a.txt",
        file_type="txt",
        created_at="2026-11-30T00:00:00",
        llm_mode="offline",
        paragraphs=[Paragraph(para_idx=0, text="内容")],
        findings=[],
        stats=ReviewStats(
            paragraphs=1,
            findings_total=0,
            by_severity={"A": 0, "B": 0, "C": 0},
            by_category={},
            by_source={},
        ),
    )


def test_disk_reports_are_pruned(tmp_path, monkeypatch):
    import api.store as store_mod

    monkeypatch.setattr(store_mod, "_REPORTS_DIR", tmp_path)
    monkeypatch.setattr(store_mod, "_MAX_DISK_REPORTS", 2)
    store = ReportStore()
    for i in range(3):
        store.save(_report(f"{i:012x}"))
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 2
    # 最新一份必须保留
    assert (tmp_path / "000000000002.json").is_file()


def test_analyze_rejects_declared_oversize(monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 10)
    r = client.post(
        "/api/analyze",
        files={"file": ("a.txt", b"x" * 100, "text/plain")},
    )
    assert r.status_code == 413


def test_deploy_entry_disables_proxy_headers():
    # uvicorn 默认会信任 X-Forwarded-For 并覆盖 request.client.host，
    # 必须在入口显式关闭，否则应用层的对端 IP 限流会被绕过。
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent.joinpath("main.py").read_text(encoding="utf-8")
    assert "proxy_headers=False" in src


def test_gate_failure_limiter_bounds_guesses():
    limiter = SlidingWindowLimiter(max_events=30, window_seconds=60)
    assert all(limiter.allow("peer") for _ in range(30))
    assert not limiter.allow("peer")
