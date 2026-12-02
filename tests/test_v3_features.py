"""v3 新功能测试：词库扩容护栏、一键修订稿、跨段一致性核查、复审轨迹。"""

from __future__ import annotations

from api.parsers.document import parse_document
from api.revise import build_revised
from api.rules.engine import RuleEngine
from api.schemas import Paragraph
from tests.test_llm_reviewer_agent import FakeLLM


def _run(text: str):
    eng = RuleEngine()
    paras = parse_document("t.txt", text.encode("utf-8"))
    fnd, sup = eng.check(paras)
    return eng, fnd, sup, paras


# ---- 词库扩容与护栏 ----

def test_traffic_department_no_false_positive():
    """「交通部门」「环保部门」等机构通称不应触发机构改名规则。"""
    _, findings, _, _ = _run("交通部门介绍，环保部门的政策已经落地，卫生部门的回复也已收到。")
    assert [f.rule_id for f in findings] == []


def test_org_rename_still_fires():
    _, findings, _, _ = _run("交通部相关政策已印发。")
    assert "GN-004" in [f.rule_id for f in findings]


def test_new_lexicon_entries():
    for pattern, rid in [
        ("他默守成规，不肯改变。", "CW-042"),
        ("这份哈蜜瓜真甜。", "CW-047"),
        ("河道完成清淤疏竣。", "CW-068"),
        ("报告里重覆罗列了数据。", "CW-058"),
    ]:
        _, findings, _, _ = _run(pattern)
        assert rid in [f.rule_id for f in findings], (rid, [f.rule_id for f in findings])


def test_fullwidth_digits():
    _, findings, _, _ = _run("会议时间为１２月３日。")
    assert "FMT-009" in [f.rule_id for f in findings]


def test_gaishu_dunhao_teaching_guard():
    """教学语境（比如/应写作等）中的概数顿号应豁免。"""
    eng, findings, sup, _ = _run("比如三、四天应写作三四天，这是规范用法。")
    assert "FMT-008" not in [f.rule_id for f in findings]
    assert sup >= 1


# ---- 一键修订稿 ----

def test_autofix_basic():
    eng, findings, _, paras = _run("第一段\n\n他迫不急待地跑出门，房间里很干躁。")
    texts, applied, changes = build_revised(paras, findings)
    assert applied == 2
    assert len(changes) == 2
    assert "迫不及待" in texts[1]
    assert "干燥" in texts[1]
    assert "迫不急待" not in texts[1]


def test_autofix_fullwidth_dynamic():
    eng, findings, _, paras = _run("会议时间为１２月３日。")
    texts, applied, changes = build_revised(paras, findings)
    assert applied == 2  # １２ 与 ３ 两个连续段分别转换
    assert "12月3日" in texts[0]
    assert all(c["to"].isascii() and c["to"].isdigit() for c in changes)


def test_autofix_skips_llm_findings():
    from api.schemas import Finding

    f = Finding(
        para_idx=0, start=0, end=2, text="任意", category="表述优化",
        severity="C", suggestion="改写", source="llm", replace_with="其他",
    )
    paras = [Paragraph(para_idx=0, text="任意内容")]
    texts, applied, changes = build_revised(paras, [f])
    assert applied == 0  # LLM 建议不自动应用


# ---- 跨段一致性核查（mock LLM）----

def _mk_consistency_llm(payload):
    class C(FakeLLM):
        async def chat_json(self, messages):
            self.calls_made += 1
            return payload
    return C([])


async def test_consistency_detects_contradiction():
    from api.llm.consistency import ConsistencyChecker

    llm = _mk_consistency_llm(
        {
            "findings": [
                {
                    "para_idx": 2,
                    "span": "报名将于12月31日截止",
                    "severity": "B",
                    "suggestion": "与P2的12月20日矛盾，请统一",
                    "basis_id": "FC-04",
                }
            ]
        }
    )
    paras = parse_document(
        "t.txt",
        "标题\n\n购票将于12月20日截止。\n\n报名将于12月31日截止。".encode(),
    )
    checker = ConsistencyChecker(llm)
    findings = await checker.check(paras, "标题")
    assert len(findings) == 1
    assert findings[0].category == "一致性问题"
    assert findings[0].basis == "FC-04"
    assert findings[0].para_idx == 2


async def test_consistency_accepts_one_based_index():
    """模型按【P#】输出 1 基序号（此处=3）时，双重校验应自动纠正到 0 基 2。"""
    from api.llm.consistency import ConsistencyChecker

    llm = _mk_consistency_llm(
        {
            "findings": [
                {
                    "para_idx": 3,
                    "span": "报名将于12月31日截止",
                    "severity": "B",
                    "suggestion": "与P2矛盾",
                    "basis_id": "FC-04",
                }
            ]
        }
    )
    paras = parse_document(
        "t.txt",
        "标题\n\n购票将于12月20日截止。\n\n报名将于12月31日截止。".encode(),
    )
    findings = await ConsistencyChecker(llm).check(paras, "标题")
    assert len(findings) == 1 and findings[0].para_idx == 2


async def test_consistency_requires_grounding():
    """无 FC-04 依据的矛盾判断直接丢弃（宁漏勿误）。"""
    from api.llm.consistency import ConsistencyChecker

    llm = _mk_consistency_llm(
        {"findings": [{"para_idx": 1, "span": "12月31日", "severity": "B",
                       "suggestion": "矛盾", "basis_id": "GB-02"}]}
    )
    paras = parse_document(
        "t.txt", "标题\n\n购票将于12月20日截止。\n\n报名将于12月31日截止。".encode()
    )
    findings = await ConsistencyChecker(llm).check(paras, "标题")
    assert findings == []


async def test_consistency_failure_returns_empty():
    from api.llm.consistency import ConsistencyChecker

    class Boom(FakeLLM):
        async def chat_json(self, messages):
            raise RuntimeError("down")

    paras = parse_document("t.txt", "标题\n\n第一段。\n\n第二段。".encode())
    findings = await ConsistencyChecker(Boom([])).check(paras, "标题")
    assert findings == []

# ---- 一致性滑窗（长稿覆盖）----

async def test_consistency_sliding_windows_cover_full_text():
    """超出单窗口字符预算的长稿：滑窗分次核查覆盖全文，全局段落序号定位正确。"""
    from api.llm.consistency import ConsistencyChecker

    # 末段（para_idx=6，窗口内位置≠全局序号）存在矛盾表述
    llm = _mk_consistency_llm(
        {
            "findings": [
                {
                    "para_idx": 6,
                    "span": "共有九个试点社区",
                    "severity": "B",
                    "suggestion": "与P1的八个试点社区矛盾",
                    "basis_id": "FC-04",
                }
            ]
        }
    )
    text = "\n\n".join(
        ["标题", "全区共有八个试点社区。"]
        + [f"第{i}段补充说明社区建设的推进情况与阶段成果。" for i in range(2, 6)]
        + ["总结时提到，共有九个试点社区。"]
    )
    paras = parse_document("t.txt", text.encode("utf-8"))
    checker = ConsistencyChecker(llm)
    checker.max_total_chars = 80  # 强制拆成多窗口
    assert len(checker._windows(paras)) > 1
    findings = await checker.check(paras, "标题")
    assert len(findings) == 1
    assert findings[0].para_idx == 6


async def test_consistency_windows_dedup_overlap():
    """相邻窗口重叠段被重复核查时，相同 span 的发现只保留一条。"""
    from api.llm.consistency import ConsistencyChecker

    llm = _mk_consistency_llm(
        {
            "findings": [
                {
                    "para_idx": 1,
                    "span": "八个试点社区",
                    "severity": "B",
                    "suggestion": "矛盾",
                    "basis_id": "FC-04",
                }
            ]
        }
    )
    text = "\n\n".join(
        ["标题", "全区共有八个试点社区。"]
        + [f"第{i}段补充说明推进情况。" for i in range(2, 8)]
    )
    paras = parse_document("t.txt", text.encode("utf-8"))
    checker = ConsistencyChecker(llm)
    checker.max_total_chars = 60
    assert len(checker._windows(paras)) > 1
    findings = await checker.check(paras, "标题")
    assert len(findings) == 1


# ---- 送审总字符预算 ----

def test_pipeline_review_char_budget(monkeypatch):
    """总字符预算：超出预算的段落被截断并显式上报（不再只按段数截断）。"""
    import asyncio

    from api.config import get_settings
    from api.pipeline import ReviewPipeline

    # Settings 类属性在 import 时定型，直接改写实例属性（monkeypatch 自动还原）
    monkeypatch.setattr(get_settings(), "max_review_chars", 60)
    text = "\n\n".join(f"第{i}段内容合计约三十个字符的稿件正文段落。" for i in range(6))
    report = asyncio.run(
        ReviewPipeline().analyze("budget.txt", text.encode("utf-8"), use_cache=False)
    )
    stats = report.stats
    assert stats.input_paragraphs == 6
    assert 0 < stats.reviewed_paragraphs < 6
    assert stats.truncated and stats.truncated_paragraphs > 0
    assert stats.coverage < 1.0
