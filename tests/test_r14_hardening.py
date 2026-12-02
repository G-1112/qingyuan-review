"""R14 加固回归：截断披露、表格/PDF 解析、依据主键、修订坐标、报告归属/加密。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from docx import Document

from api.agent.verify import VerifyAgent
from api.config import get_settings
from api.pipeline import ReviewPipeline
from api.report import build_report
from api.retrieval.tfidf import CorpusRetriever, load_corpus
from api.revise import build_revised
from api.rules.engine import RuleEngine
from api.schemas import Finding, Paragraph, Report, ReviewStats
from api.store import ReportStore

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _report(report_id: str, text: str = "稿件") -> Report:
    return Report(
        report_id=report_id,
        filename="a.txt",
        file_type="txt",
        created_at="2026-11-30T00:00:00",
        llm_mode="offline",
        paragraphs=[Paragraph(para_idx=0, text=text)],
        findings=[],
        stats=ReviewStats(
            paragraphs=1,
            findings_total=0,
            by_severity={"A": 0, "B": 0, "C": 0},
            by_category={},
            by_source={},
        ),
    )


def test_long_document_truncation_is_disclosed(monkeypatch):
    raw = "\n\n".join(f"第{i}段内容。" for i in range(1, 36)).encode()
    # 默认段数上限已提升至 100；此处显式压回 30 验证截断披露逻辑
    from api.config import get_settings

    monkeypatch.setattr(get_settings(), "max_paragraphs", 30)
    rep = asyncio.run(ReviewPipeline().analyze("long.txt", raw))
    assert len(rep.paragraphs) == 30
    assert rep.stats.input_paragraphs == 35
    assert rep.stats.reviewed_paragraphs == 30
    assert rep.stats.truncated_paragraphs == 5
    assert rep.stats.truncated is True
    assert rep.stats.coverage < 1.0


def test_long_paragraph_truncation_is_disclosed():
    raw = ("字" * 2000).encode()
    rep = asyncio.run(ReviewPipeline().analyze("long.txt", raw))
    assert len(rep.paragraphs[0].text) == 1500
    assert rep.stats.truncated_chars == 500
    assert rep.stats.truncated is True
    assert rep.stats.reviewed_chars == 1500


def test_docx_tables_headers_footers_are_parsed():
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "页眉栏目"
    doc.add_paragraph("正文第一段。")
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "关键数字：123"
    table.cell(0, 1).text = "人名：张三"
    doc.sections[0].footer.paragraphs[0].text = "页脚日期 2026-11-30"
    buf = __import__("io").BytesIO()
    doc.save(buf)
    from api.parsers.document import parse_document

    texts = [p.text for p in parse_document("a.docx", buf.getvalue())]
    joined = "\n".join(texts)
    assert "页眉栏目" in joined
    assert "关键数字：123" in joined and "人名：张三" in joined
    assert "页脚日期 2026-11-30" in joined


def test_pdf_text_is_parsed():
    from api.parsers.document import parse_document

    raw = (FIXTURES / "simple.pdf").read_bytes()
    texts = [p.text for p in parse_document("a.pdf", raw)]
    assert any("Qingyuan PDF test" in t for t in texts)


def test_verify_basis_lookup_all_ids():
    agent = VerifyAgent(None, CorpusRetriever(), RuleEngine())  # type: ignore[arg-type]
    ids = [e.id for e in load_corpus()]
    assert len(ids) == 43
    assert all(agent.basis_entry(i) is not None for i in ids)


def test_revised_change_coordinates_point_to_final_text():
    text = "他被称为老外，后来环保部改名，最后结束。"
    f1 = Finding(
        para_idx=0, start=text.find("老外"), end=text.find("老外") + 2, text="老外",
        severity="B", source="rule", rule_id="BT-007", replace_with="外国人",
    )
    f2 = Finding(
        para_idx=0, start=text.find("环保部"), end=text.find("环保部") + 3, text="环保部",
        severity="B", source="rule", rule_id="GN-001", replace_with="生态环境部",
    )
    texts, applied, changes = build_revised([Paragraph(para_idx=0, text=text)], [f1, f2])
    assert applied == 2
    for c in changes:
        assert texts[0][c["start"] : c["end"]] == c["to"]


def test_report_title_scans_past_first_paragraph():
    ps = [
        Paragraph(para_idx=0, text="这是正文第一段。", is_title=False),
        Paragraph(para_idx=1, text="真正的标题", is_title=True),
    ]
    rep = build_report(
        report_id="0123456789ab", filename="a.txt", file_type="txt",
        paragraphs=ps, findings=[], llm_mode="offline", llm_calls=0,
        elapsed_ms=1, guard_suppressed=0,
    )
    assert rep.title == "真正的标题"


def test_report_ownership_blocks_other_client(tmp_path, monkeypatch):
    import api.store as store_mod

    monkeypatch.setattr(store_mod, "_REPORTS_DIR", tmp_path)
    monkeypatch.setattr(get_settings(), "review_access_code", "")
    store = ReportStore()
    store.save(_report("111111111111"), owner="c:alice")
    assert store.get("111111111111", owner="c:alice") is not None
    assert store.get("111111111111", owner="c:bob") is None


def test_report_at_rest_is_encrypted(tmp_path, monkeypatch):
    import api.store as store_mod

    monkeypatch.setattr(store_mod, "_REPORTS_DIR", tmp_path)
    monkeypatch.setattr(get_settings(), "review_access_code", "test-secret")
    store = ReportStore()
    store.save(_report("222222222222", text="机密稿件内容"), owner="c:alice")
    raw = (tmp_path / "222222222222.json").read_text(encoding="utf-8")
    assert "机密稿件内容" not in raw
    assert "enc" in json.loads(raw)
    # 新实例强制走磁盘解密路径
    assert ReportStore().get("222222222222", owner="c:alice") is not None


def test_rule_engines_are_per_request_isolated():
    a = RuleEngine()
    a.check([Paragraph(para_idx=0, text="比如三、四天应写作三四天，这是规范用法。")])
    spans_a = a.suppressed_spans
    b = RuleEngine()
    b.check([Paragraph(para_idx=0, text="这是一段普通正文。")])
    assert spans_a and b.suppressed_spans == []
    assert spans_a is not b.suppressed_spans


def test_llm_request_scope_counts_are_isolated():
    from api.llm.client import LLMClient

    llm = LLMClient.__new__(LLMClient)

    async def worker() -> int:
        with llm.request_scope() as counter:
            await asyncio.sleep(0.01)
            counter[0] += 1
            return counter[0]

    async def main():
        return await asyncio.gather(worker(), worker())

    assert asyncio.run(main()) == [1, 1]


def test_require_secure_fails_closed(monkeypatch):
    from api.config import Settings

    s = Settings()
    monkeypatch.setattr(s, "require_secure", True)
    monkeypatch.setattr(s, "review_access_code", "")
    with pytest.raises(RuntimeError, match="REVIEW_ACCESS_CODE"):
        s.validate_runtime()

    monkeypatch.setattr(s, "review_access_code", "code")
    monkeypatch.setattr(s, "_llm_api_key", "k")
    monkeypatch.setattr(s, "llm_daily_budget", 0)
    with pytest.raises(RuntimeError, match="LLM_DAILY_BUDGET"):
        s.validate_runtime()


def test_same_content_cache_hit_returns_new_report_id():
    from api.cache import report_cache

    report_cache._items.clear()
    pipe = ReviewPipeline()
    raw = "缓存测试稿件\n\n他迫不急待地离开。".encode()
    first = asyncio.run(pipe.analyze("cache.txt", raw))
    second = asyncio.run(pipe.analyze("cache.txt", raw))
    assert first.cached is False
    assert second.cached is True
    assert first.report_id != second.report_id
    assert second.stats.llm_calls == 0


def test_async_job_reports_progress_and_result():
    import time

    from tests.test_pipeline_routers import client

    r = client.post(
        "/api/analyze_async",
        files={"file": ("async.txt", "异步测试\n\n他迫不急待地离开。".encode(), "text/plain")},
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    status = {}
    for _ in range(200):
        status = client.get(f"/api/jobs/{job_id}").json()
        if status.get("status") in {"done", "error", "cancelled"}:
            break
        time.sleep(0.01)
    assert status.get("status") == "done", status
    assert status.get("progress") == 100
    assert status.get("report_id")
    assert client.get(f"/api/report/{status['report_id']}").status_code == 200


def test_server_side_batch_returns_per_file_results():
    from tests.test_pipeline_routers import client

    r = client.post(
        "/api/analyze_batch",
        files=[
            ("files", ("b1.txt", "批量一\n\n他迫不急待地离开。".encode(), "text/plain")),
            ("files", ("b2.txt", "批量二\n\n报名截止3月15日。".encode(), "text/plain")),
        ],
    )
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert len(results) == 2
    assert all(x["status"] == "done" and x["report_id"] for x in results)


def test_reviewer_progress_callback_reports_each_paragraph():
    from api.llm.reviewer import ParagraphReviewer

    reviewer = ParagraphReviewer(None, CorpusRetriever())  # type: ignore[arg-type]
    seen: list[tuple[int, int]] = []

    async def fake(para, title):  # noqa: ANN001, ARG001
        await asyncio.sleep(0)
        return [], True

    reviewer.review_paragraph = fake  # type: ignore[method-assign]
    paras = [Paragraph(para_idx=i, text=f"第{i}段。") for i in range(3)]
    result = asyncio.run(reviewer.review(paras, "标题", on_progress=lambda d, t: seen.append((d, t))))
    assert result.raw_ok == 3
    assert sorted(seen) == [(1, 3), (2, 3), (3, 3)]


def test_job_cancel_marks_cancelled():
    from api.jobs import JobStore

    class SlowPipeline:
        async def analyze(self, filename, raw, progress=None, use_cache=True):  # noqa: ANN001, ARG002
            if progress:
                progress(10, "slow")
            await asyncio.sleep(1)

    async def main():
        store = JobStore(max_concurrent=1)
        job = store.create("c:alice", "a.txt")
        store.start(job, SlowPipeline(), b"x")  # type: ignore[arg-type]
        await asyncio.sleep(0.01)
        store.cancel(job)
        await asyncio.sleep(0.05)
        return job

    job = asyncio.run(main())
    assert job.status == "cancelled"


def test_batch_reports_invalid_file_without_500():
    from tests.test_pipeline_routers import client

    r = client.post(
        "/api/analyze_batch",
        files=[
            ("files", ("bad.exe", b"MZ", "application/octet-stream")),
            ("files", ("ok.txt", "正常稿件。".encode(), "text/plain")),
        ],
    )
    assert r.status_code == 200
    results = r.json()["results"]
    assert results[0]["status"] == "error"
    assert results[1]["status"] == "done"


def test_async_job_is_owner_scoped():
    from fastapi.testclient import TestClient

    from api.main import app
    from tests.test_pipeline_routers import client

    r = client.post(
        "/api/analyze_async",
        files={"file": ("owner.txt", "归属测试。".encode(), "text/plain")},
    )
    job_id = r.json()["job_id"]
    other = TestClient(app)
    assert other.get(f"/api/jobs/{job_id}").status_code == 404


def test_report_exports_and_chat_offline_paths():
    from tests.test_pipeline_routers import client

    r = client.post(
        "/api/analyze",
        files={"file": ("exp.txt", "导出测试\n\n他迫不急待地离开。".encode(), "text/plain")},
    )
    rid = r.json()["report_id"]
    md = client.get(f"/api/report/{rid}/export?fmt=md")
    assert md.status_code == 200 and "content" in md.json()
    docx = client.get(f"/api/report/{rid}/export?fmt=docx")
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    rev = client.get(f"/api/report/{rid}/revised?fmt=docx")
    assert rev.status_code == 200 and rev.content[:2] == b"PK"
    chat = client.post(f"/api/report/{rid}/chat", json={"question": "有什么问题？"})
    assert chat.status_code == 400  # 离线模式不支持问答


def test_job_store_marks_running_jobs_interrupted_after_restart(tmp_path):
    from api.jobs import JobStore

    first = JobStore()
    first.dir = tmp_path
    job = first.create("c:alice", "restart.txt")
    job.status = "running"
    first._persist(job)
    second = JobStore()
    second.dir = tmp_path
    second._load()
    restored = second.get(job.job_id, "c:alice")
    assert restored is not None
    assert restored.status == "error"
    assert "重启" in restored.error


def test_async_batch_job_has_per_item_progress():
    import time

    from fastapi.testclient import TestClient

    from api.main import app

    client = TestClient(app)

    r = client.post(
        "/api/analyze_batch_async",
        files=[
            ("files", ("ab1.txt", "批量异步一。".encode(), "text/plain")),
            ("files", ("ab2.txt", "批量异步二。".encode(), "text/plain")),
        ],
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    status = {}
    for _ in range(200):
        status = client.get(f"/api/jobs/{job_id}").json()
        if status.get("status") in {"done", "error", "cancelled"}:
            break
        time.sleep(0.01)
    assert status.get("status") == "done"
    assert len(status.get("items", [])) == 2
    assert all(x["status"] == "done" and x["report_id"] for x in status["items"])


def test_meta_exposes_cache_and_job_metrics():
    from tests.test_pipeline_routers import client

    body = client.get("/api/meta").json()
    assert "cache_stats" in body and "job_stats" in body
    assert {"hits", "misses", "size"} <= set(body["cache_stats"])
    assert "active" in body["job_stats"]


def test_async_endpoints_reject_bad_inputs():
    from fastapi.testclient import TestClient

    from api.main import app

    c = TestClient(app)
    assert c.post(
        "/api/analyze_async", files={"file": ("x.exe", b"MZ", "application/octet-stream")}
    ).status_code == 400
    assert c.post("/api/analyze_sample_async", json={"sample_id": "../x"}).status_code == 400
    assert c.post("/api/analyze_sample_async", json={"sample_id": "S-NOT-EXIST"}).status_code == 404
    six = [("files", (f"x{i}.txt", b"x", "text/plain")) for i in range(6)]
    assert c.post("/api/analyze_batch_async", files=six).status_code == 400


def test_report_export_rejects_unknown_format():
    from fastapi.testclient import TestClient

    from api.main import app

    client = TestClient(app)
    r = client.post(
        "/api/analyze",
        files={"file": ("fmt.txt", "格式测试。".encode(), "text/plain")},
    )
    rid = r.json()["report_id"]
    assert client.get(f"/api/report/{rid}/export?fmt=xml").status_code == 400
    assert client.get(f"/api/report/{rid}/revised?fmt=json").status_code == 200


def test_job_cancel_endpoint_returns_terminal_state():
    from fastapi.testclient import TestClient

    from api.main import app

    c = TestClient(app)
    r = c.post(
        "/api/analyze_async",
        files={"file": ("cancel.txt", "取消测试。".encode(), "text/plain")},
    )
    jid = r.json()["job_id"]
    cancel = c.post(f"/api/jobs/{jid}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["status"] == "cancelled"


def test_job_batch_item_error_and_metrics(tmp_path):
    from api.jobs import JobStore

    class BadPipeline:
        async def analyze(self, filename, raw, progress=None, use_cache=True):  # noqa: ANN001, ARG002
            if progress:
                progress(10, "bad")
            raise ValueError("bad")

    async def main():
        store = JobStore(max_concurrent=1)
        store.dir = tmp_path
        store._jobs.clear()
        job = store.create("c:alice", "batch")
        store.start_batch(job, BadPipeline(), [("a.txt", b"a"), ("b.txt", b"b")])  # type: ignore[arg-type]
        for _ in range(100):
            if job.status in {"done", "error", "cancelled"}:
                break
            await asyncio.sleep(0.01)
        return store, job

    store, job = asyncio.run(main())
    # 全部失败 → error；部分失败 → partial（见 test_async_batch_partial_when_one_item_fails）
    assert job.status == "error"
    assert all(x["status"] == "error" for x in job.items)
    metrics = store.metrics()
    assert metrics["total"] == 1
    assert metrics["error"] == 1
    assert metrics["active"] == 0


def test_session_claims_include_role():
    from api.ratelimit import issue_session_token, session_claims, verify_session_token

    token, _ = issue_session_token("alice", "admin")
    claims = session_claims(token)
    assert claims == {"username": "alice", "role": "admin"}
    assert verify_session_token(token) is True
    assert session_claims(token + "x") is None


def test_review_users_config_parsing(monkeypatch):
    from api.config import Settings

    s = Settings()
    monkeypatch.setattr(s, "review_access_code", "")
    monkeypatch.setattr(
        s, "review_users_json", '{"alice":{"code":"a","role":"reviewer"},"root":"r"}'
    )
    users = s.review_users
    assert users["alice"] == {"code": "a", "role": "reviewer"}
    assert users["root"]["role"] == "reviewer"
    assert s.gate_enabled is True


def test_admin_metrics_requires_admin_role():
    from fastapi.testclient import TestClient

    from api.main import app

    assert TestClient(app).get("/api/admin/metrics").status_code == 403


def test_job_sse_stream_returns_terminal_event():
    from fastapi.testclient import TestClient

    from api.main import app

    c = TestClient(app)
    r = c.post(
        "/api/analyze_async",
        files={"file": ("sse.txt", "SSE 测试。".encode(), "text/plain")},
    )
    jid = r.json()["job_id"]
    with c.stream("GET", f"/api/jobs/{jid}/events") as stream:
        assert stream.status_code == 200
        assert "text/event-stream" in stream.headers["content-type"]
        lines = list(stream.iter_lines())
    data = [x for x in lines if x.startswith("data:")]
    assert data and '"status"' in data[-1]

def test_async_batch_partial_when_one_item_fails():
    """批量中单篇失败：整体状态为 partial（而非误导性的 done），逐项状态可见。"""
    import time

    from fastapi.testclient import TestClient

    from api.main import app

    client = TestClient(app)
    r = client.post(
        "/api/analyze_batch_async",
        files=[
            ("files", ("ok.txt", "正常稿件，没有差错。".encode(), "text/plain")),
            (
                "files",
                (
                    "bad.docx",
                    b"not-a-real-zip",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
        ],
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    status = {}
    for _ in range(200):
        status = client.get(f"/api/jobs/{job_id}").json()
        if status.get("status") in {"done", "partial", "error", "cancelled"}:
            break
        time.sleep(0.01)
    assert status.get("status") == "partial", status
    by_name = {x["filename"]: x for x in status["items"]}
    assert by_name["ok.txt"]["status"] == "done" and by_name["ok.txt"]["report_id"]
    assert by_name["bad.docx"]["status"] == "error"
