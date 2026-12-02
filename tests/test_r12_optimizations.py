"""审校问答（R3）与 R1 安全项测试。"""

from __future__ import annotations

from types import SimpleNamespace

from api.config import get_settings
from api.retrieval.tfidf import CorpusRetriever
from api.schemas import Finding, Paragraph, ReviewStats
from tests.test_llm_reviewer_agent import FakeLLM

# ---- ReviewChat（mock）----

async def test_chat_grounded_answer():
    from api.llm.chat import ReviewChat

    class ChatLLM(FakeLLM):
        async def chat(self, messages, *, tools=None, force_json=False):
            self.calls_made += 1
            return SimpleNamespace(content="「南朝鲜」是旧译，应称韩国（依据 XH-02）。", tool_calls=None)

    chat = ReviewChat(ChatLLM([]), CorpusRetriever())
    report = _mk_report()
    result = await chat.ask(report, "南朝鲜为什么要改？", [])
    assert "韩国" in result["answer"]
    assert len(result["basis_ids"]) >= 1


async def test_chat_history_truncated():
    from api.llm.chat import ReviewChat

    class ChatLLM(FakeLLM):
        async def chat(self, messages, *, tools=None, force_json=False):
            self.calls_made += 1
            # system + history(≤8) + user → 总消息数 ≤ 10
            assert len(messages) <= 10
            assert messages[-1]["role"] == "user"
            return SimpleNamespace(content="ok", tool_calls=None)

    chat = ReviewChat(ChatLLM([]), CorpusRetriever())
    history = [{"role": "user", "content": f"q{i}"} for i in range(10)]
    await chat.ask(_mk_report(), "问题", history)


def test_chat_report_block_truncates_findings():
    from api.llm.chat import ReviewChat

    chat = ReviewChat(FakeLLM([]), CorpusRetriever())
    report = _mk_report(n=30)
    block = chat._report_block(report)
    assert block.count("- F") == 20  # 只保留前 20 条


# ---- R1：门禁保护 docs / openapi ----

def test_gate_blocks_docs_when_enabled():
    from fastapi.testclient import TestClient

    from api.main import app

    client = TestClient(app)
    settings = get_settings()
    settings.review_access_code = "DOCGATE1"
    try:
        assert client.get("/api/docs").status_code == 401
        assert client.get("/api/openapi.json").status_code == 401
        # 携带 ?code= 直链可访问
        assert client.get("/api/docs?code=DOCGATE1").status_code == 200
    finally:
        settings.review_access_code = ""
    assert client.get("/api/docs").status_code == 200


def _mk_report(n: int = 2):
    from api.schemas import Report

    findings = [
        Finding(
            para_idx=0, start=0, end=2, text=f"词{i}", category="易错词",
            severity="B", suggestion="s", source="llm", finding_id=f"F{i+1:03d}",
        )
        for i in range(n)
    ]
    return Report(
        report_id="rtest01", filename="a.txt", file_type="txt",
        created_at="2026-11-25T00:00:00", llm_mode="llm", title="标题",
        paragraphs=[Paragraph(para_idx=0, text="内容")],
        findings=findings,
        stats=ReviewStats(
            paragraphs=1, findings_total=n, by_severity={"B": n},
            by_category={"易错词": n}, by_source={"llm": n},
        ),
    )
