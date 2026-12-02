"""LLM 审校与复审 Agent 测试（全 mock，不消耗真实词元）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from api.agent.verify import VerifyAgent
from api.llm.reviewer import ParagraphReviewer
from api.retrieval.tfidf import CorpusRetriever
from api.rules.engine import RuleEngine
from api.schemas import Paragraph


class FakeLLM:
    """可脚本化的假 LLM。steps 依次弹出；每步为 dict（JSON 内容）或 dict(tool_calls=...)。"""

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls_made = 0

    async def chat(self, messages, *, tools=None, force_json=False):
        self.calls_made += 1
        step = self.steps.pop(0)
        if "tool_calls" in step:
            tcs = []
            for i, tc in enumerate(step["tool_calls"]):
                tcs.append(
                    SimpleNamespace(
                        id=f"tc{i}",
                        function=SimpleNamespace(
                            name=tc["name"],
                            arguments=json.dumps(tc["args"], ensure_ascii=False),
                        ),
                    )
                )
            return SimpleNamespace(content=step.get("content", ""), tool_calls=tcs)
        return SimpleNamespace(content=json.dumps(step, ensure_ascii=False), tool_calls=None)

    async def chat_json(self, messages):
        msg = await self.chat(messages)
        return json.loads(msg.content)


@pytest.fixture
def reviewer():
    return ParagraphReviewer(FakeLLM([]), CorpusRetriever())


async def test_review_span_and_basis(reviewer):
    # 固定检索结果，保证 basis_id 在 valid_ids 中
    class FakeRetriever:
        def search_text(self, query, top_k=3):
            from api.retrieval.tfidf import load_corpus

            return [e for e in load_corpus() if e.id == "GB-02"]

    reviewer.retriever = FakeRetriever()
    reviewer.llm.steps = [
        {
            "findings": [
                {
                    "span": "凯旋归来",
                    "category": "语法搭配",
                    "severity": "B",
                    "suggestion": "改为\"凯旋\"或\"胜利归来\"",
                    "basis_id": None,
                    "reason": "语义重复",
                },
                {
                    "span": "三百多人",
                    "category": "事实性存疑",
                    "severity": "A",
                    "suggestion": "核实人数",
                    "basis_id": "GB-02",
                },
            ]
        }
    ]
    para = Paragraph(para_idx=0, text="活动结束后，队员们凯旋归来，现场共有三百多人。")
    findings, ok = await reviewer.review_paragraph(para, "标题")
    assert ok
    # 无依据的发现被丢弃（防风格类噪音）；有依据的保留原严重度
    assert len(findings) == 1
    f0 = findings[0]
    assert f0.text == "三百多人"
    assert f0.severity == "A"
    assert f0.basis == "GB-02"


async def test_review_unknown_span_skipped(reviewer):
    reviewer.llm.steps = [
        {
            "findings": [
                {"span": "不存在的原文片段", "category": "表述优化", "severity": "B", "suggestion": "x"}
            ]
        }
    ]
    para = Paragraph(para_idx=0, text="正常内容。")
    findings, ok = await reviewer.review_paragraph(para, "")
    assert ok and findings == []


async def test_review_llm_failure(reviewer):
    async def boom(*a, **k):
        raise RuntimeError("api down")

    reviewer.llm.chat_json = boom
    para = Paragraph(para_idx=0, text="正常内容。")
    findings, ok = await reviewer.review_paragraph(para, "")
    assert ok is False and findings == []


async def test_verify_agent_tool_loop():
    llm = FakeLLM(
        [
            {"tool_calls": [{"name": "corpus_search", "args": {"query": "涉台表述"}}]},
            {
                "verdicts": [
                    {"index": 0, "action": "keep", "severity": "A", "reason": "依据确凿"},
                    {"index": 1, "action": "drop", "reason": "误报"},
                ]
            },
        ]
    )
    agent = VerifyAgent(llm, CorpusRetriever(), RuleEngine())
    f_keep = _mk_finding("台湾当局宣布", "A")
    f_drop = _mk_finding("无依据的内容", "B")
    updated, trajectory = await agent.verify([f_keep, f_drop])
    assert len(trajectory) == 1 and trajectory[0]["tool"] == "corpus_search"
    assert len(updated) == 1
    assert updated[0] is f_keep


async def test_verify_agent_no_tool_direct_verdict():
    llm = FakeLLM([{"verdicts": [{"index": 0, "action": "downgrade", "severity": "C", "reason": "存疑"}]}])
    agent = VerifyAgent(llm, CorpusRetriever(), RuleEngine())
    f = _mk_finding("某存疑表述", "B")
    updated, trajectory = await agent.verify([f])
    assert trajectory == []
    assert updated and updated[0].severity == "C"


async def test_verify_agent_invalid_json_keeps_all():
    llm = FakeLLM([{"tool_calls": []}, ])
    agent = VerifyAgent(llm, CorpusRetriever(), RuleEngine())
    f = _mk_finding("任意", "B")
    updated, _ = await agent.verify([f])
    # 裁决解析失败 → 原样保留（宁漏勿误，不丢真发现）
    assert updated == [f]


async def test_verify_upgrade_requires_basis_for_llm():
    """接地护栏：LLM 来源发现升级 A/B 必须有语料依据，否则强制 C。"""
    agent = VerifyAgent(FakeLLM([{"verdicts": [
        {"index": 0, "action": "keep", "severity": "A", "reason": "无依据升级"},
        {"index": 1, "action": "keep", "severity": "A", "reason": "有依据升级", "basis_id": "FC-04"},
        {"index": 2, "action": "keep", "severity": "B", "reason": "无依据升B"},
    ]}]), CorpusRetriever(), RuleEngine())
    f_no_basis = _mk_finding("无依据发现", "B")
    f_with_basis = _mk_finding("有依据发现", "B")
    f_with_basis.basis = "FC-04"
    f_up_b = _mk_finding("升级B无依据", "C")
    updated, _ = await agent.verify([f_no_basis, f_with_basis, f_up_b])
    assert updated[0].severity == "C"      # 无依据升级被强制降 C
    assert updated[1].severity == "A"      # 有依据升级放行
    assert updated[1].basis == "FC-04"
    assert updated[2].severity == "C"      # C→B 无依据同样拦下


async def test_verify_upgrade_rule_source_unaffected():
    """规则来源发现的依据由词库 source 标签承载（basis_quote），升级不受 LLM 接地护栏限制。"""
    from api.schemas import Finding

    f = Finding(
        para_idx=0, start=0, end=4, text="迫不急待", category="易错词",
        severity="B", suggestion="s", source="rule", rule_id="CW-001",
        basis_quote="公开常见编校差错对照表（整理稿）",
    )
    verdict = {"verdicts": [{"index": 0, "action": "keep", "severity": "A", "reason": "确认"}]}
    agent = VerifyAgent(FakeLLM([verdict]), CorpusRetriever(), RuleEngine())
    updated, _ = await agent.verify([f])
    assert updated[0].severity == "A"


def test_llm_extra_body_parsing():
    """LLM_EXTRA_BODY 配置解析：合法 JSON dict 生效，其余一律安全降级为空。"""
    from api.config import Settings

    orig = Settings.llm_extra_body
    try:
        Settings.llm_extra_body = '{"thinking":{"type":"disabled"}}'
        assert Settings().llm_extra_body_dict == {"thinking": {"type": "disabled"}}
        Settings.llm_extra_body = ""
        assert Settings().llm_extra_body_dict == {}
        Settings.llm_extra_body = "not-json"
        assert Settings().llm_extra_body_dict == {}
        Settings.llm_extra_body = "[1,2]"
        assert Settings().llm_extra_body_dict == {}
    finally:
        Settings.llm_extra_body = orig


async def test_llm_client_retries_empty_content(monkeypatch):
    """空回复护栏：供应商偶发空 content 自动重试，直至拿到有效内容。"""
    from types import SimpleNamespace

    from api.config import Settings
    from api.llm.client import LLMClient

    monkeypatch.setattr(Settings, "_llm_api_key", "test-key")

    class FakeResp:
        def __init__(self, content):
            self.choices = [
                SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=None))
            ]

    class FakeCompletions:
        def __init__(self, contents):
            self.contents = list(contents)
            self.n = 0

        async def create(self, **kwargs):
            self.n += 1
            return FakeResp(self.contents.pop(0))

    c = LLMClient()
    fake = FakeCompletions(["", "", "连通"])
    c._client = SimpleNamespace(chat=SimpleNamespace(completions=fake), max_retries=2)
    msg = await c.chat([{"role": "user", "content": "hi"}])
    assert msg.content == "连通"
    assert fake.n == 3

    # 全空 → 重试耗尽后抛错（上层按段落失败降级处理）
    fake2 = FakeCompletions(["", "", "", ""])
    c._client = SimpleNamespace(chat=SimpleNamespace(completions=fake2), max_retries=2)
    try:
        await c.chat([{"role": "user", "content": "hi"}])
        raised = False
    except Exception:
        raised = True
    assert raised and fake2.n == 3


def _mk_finding(text, severity):
    from api.schemas import Finding

    return Finding(
        para_idx=0,
        start=0,
        end=len(text),
        text=text,
        category="导向与表述规范",
        severity=severity,
        suggestion="s",
        source="llm",
    )

async def test_chat_does_not_retry_non_retryable_errors(monkeypatch):
    """4xx 等不可重试错误：SDK 直接抛出，外层绝不重试（防双重重试烧配额）。"""
    from api.config import Settings
    from api.llm.client import LLMClient

    monkeypatch.setattr(Settings, "_llm_api_key", "test-key")
    c = LLMClient()

    class FailCompletions:
        def __init__(self):
            self.n = 0

        async def create(self, **kwargs):
            self.n += 1
            raise RuntimeError("400 invalid request")

    fail = FailCompletions()
    c._client = SimpleNamespace(chat=SimpleNamespace(completions=fail), max_retries=2)
    try:
        await c.chat([{"role": "user", "content": "hi"}])
        raised = False
    except RuntimeError:
        raised = True
    assert raised and fail.n == 1
