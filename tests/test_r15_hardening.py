"""R15 加固：会话密钥、配额暴露、404 文案、存储关闭钩子、滑窗边界去重。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from api.config import _FALLBACK_SESSION_SECRET, ROOT_DIR, get_settings
from api.llm.client import LLMClient
from api.llm.consistency import ConsistencyChecker
from api.main import app
from api.schemas import Paragraph


def test_session_secret_not_hardcoded():
    assert _FALLBACK_SESSION_SECRET != "qingyuan-fallback"
    assert len(_FALLBACK_SESSION_SECRET) >= 32
    s = get_settings()
    assert s.session_secret != "qingyuan-fallback"


def test_budget_metrics_reflect_used_and_limit(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_daily_budget", 10)
    LLMClient.reset_budget()
    with LLMClient._daily_lock:
        LLMClient._daily_counter["global"] = 3
    m = LLMClient.budget_metrics()
    assert m["limit"] == 10
    assert m["used"] == 3
    assert m["remaining"] == 7
    assert m["unlimited"] is False
    LLMClient.reset_budget()
    monkeypatch.setattr(s, "llm_daily_budget", 0)
    m2 = LLMClient.budget_metrics()
    assert m2["unlimited"] is True
    assert m2["remaining"] is None


def test_meta_exposes_budget_stats():
    r = TestClient(app).get("/api/meta")
    assert r.status_code == 200
    budget = r.json()["budget_stats"]
    assert {"limit", "used", "remaining", "unlimited"} <= budget.keys()


def test_report_404_explains_both_real_causes():
    r = TestClient(app).get("/api/report/deadbeef1234")
    assert r.status_code == 404
    detail = r.json()["detail"]
    assert "过期" in detail and "账号" in detail


def test_lifespan_closes_storage_backends(monkeypatch):
    calls: list[str] = []
    from api.main import job_store, report_store

    monkeypatch.setattr(report_store, "close", lambda: calls.append("report"))
    monkeypatch.setattr(job_store, "close", lambda: calls.append("job"))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
    assert calls == ["report", "job"]


def test_window_overlap_only_when_boundary_has_fact_anchor(monkeypatch):
    checker = ConsistencyChecker(llm=None)  # type: ignore[arg-type]
    monkeypatch.setattr(checker, "max_total_chars", 60)

    def make(idx: int, text: str) -> Paragraph:
        return Paragraph(para_idx=idx, text=text)

    # 边界段无数字/日期锚点：任何段落都只出现在 1 个窗口
    plain = [make(i, "市民在绿道散步并拍照留念。") for i in range(6)]
    w_plain = checker._windows(plain)
    flat = [p.para_idx for w in w_plain for p in w]
    assert len(flat) == len(set(flat)) == 6

    # 边界段含数量锚点：该段在相邻窗口重复一次，覆盖跨窗矛盾
    anchored = [
        make(i, "试点社区共八个。") if i == 2 else make(i, "市民在绿道散步并拍照留念。")
        for i in range(6)
    ]
    w_anchor = checker._windows(anchored)
    appearances = sum(1 for w in w_anchor for p in w if p.para_idx == 2)
    assert appearances == 2


def test_krippendorff_alpha_perfect_and_disagree(tmp_path):
    import sys

    sys.path.insert(0, str(ROOT_DIR / "scripts"))
    from inter_annotator_agreement import krippendorff_alpha

    a = {f"U{i}": [{"category": "易错词" if i < 3 else "标点与格式"}] for i in range(1, 5)}
    assert krippendorff_alpha(a, a)["alpha"] == 1.0
    b = {f"U{i}": [] for i in range(1, 5)}
    assert krippendorff_alpha(a, b)["alpha"] < 0


def test_iaa_export_template_has_no_labels(tmp_path):
    import sys

    sys.path.insert(0, str(ROOT_DIR / "scripts"))
    from inter_annotator_agreement import export_template

    src = ROOT_DIR / "data" / "evalset" / "holdout.jsonl"
    out = tmp_path / "second.jsonl"
    assert export_template(src, out) == 26
    rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
    assert all(r["labels"] == [] for r in rows)
    assert all(r["paragraphs"] for r in rows)


def test_a_level_expansion_spans_and_total():
    d = json.loads((ROOT_DIR / "data" / "evalset" / "a_level_expansion.json").read_text(encoding="utf-8"))
    ext = json.loads((ROOT_DIR / "data" / "evalset" / "extension.json").read_text(encoding="utf-8"))
    main_a = sum(
        1
        for name in ("dev.jsonl", "holdout.jsonl")
        for line in (ROOT_DIR / "data" / "evalset" / name).read_text(encoding="utf-8").splitlines()
        for lab in json.loads(line)["labels"]
        if lab.get("severity") == "A"
    )
    ext_a = sum(1 for m in ext["manuscripts"] for lab in m["labels"] if lab.get("severity") == "A")
    new_a = sum(1 for m in d["manuscripts"] for lab in m["labels"] if lab.get("severity") == "A")
    assert len(d["manuscripts"]) == 12
    assert new_a == 12 and main_a + ext_a + new_a >= 20
    for m in d["manuscripts"]:
        assert len(m["paragraphs"]) == 6
        for lab in m["labels"]:
            assert lab["span"] in m["paragraphs"][lab["para_idx"]]


def test_a_level_guard_does_not_hide_banned_term_next_to_word_norm():
    from api.rules.engine import RuleEngine

    text = "项目组在自动化改造中参考了南朝鲜港口的理货系统接口规范，但算法由本地团队开发。"
    paras = [Paragraph(para_idx=1, text=text)]
    findings, _ = RuleEngine().check(paras)
    assert any(f.rule_id == "BT-001" for f in findings)

    # 显式引述语境仍豁免
    quoted = [Paragraph(para_idx=1, text="“南朝鲜”是错误表述，应称韩国。")]
    findings2, _ = RuleEngine().check(quoted)
    assert all(f.rule_id != "BT-001" for f in findings2)

    # 司法定性语境（BT-008 专属护栏）仍豁免
    judicial = [Paragraph(para_idx=1, text="法院依法判决后，他成为杀人犯。")]
    findings3, _ = RuleEngine().check(judicial)
    assert all(f.rule_id != "BT-008" for f in findings3)


def test_span_agreement_normalizes_para_idx_convention():
    """主集为 0-based、标注工具为 1-based；span_agreement 须按 span 所在段归一后比对。"""
    import sys

    sys.path.insert(0, str(ROOT_DIR / "scripts"))
    from inter_annotator_agreement import span_agreement

    a = {"U1": {"labels": [{"para_idx": 0, "span": "南朝鲜", "category": "禁用词与规范用语", "severity": "A"}],
                "paragraphs": ["南朝鲜代表团到访。"]}}
    b = {"U1": {"labels": [{"para_idx": 1, "span": "南朝鲜", "category": "禁用词与规范用语", "severity": "A"}],
                "paragraphs": ["南朝鲜代表团到访。"]}}
    r = span_agreement(a, b)
    assert r["exact_matches"] == 1 and r["overlap_matches"] == 1
    assert r["exact_rate"] == 1.0


def test_span_agreement_reports_real_second_annotator():
    """真实第二标注结果（若已交付）：类别级 α ≥ 0.8、span 重叠 ≥ 0.9。"""
    import sys

    holdout = ROOT_DIR / "data" / "evalset" / "holdout.jsonl"
    second = ROOT_DIR / "data" / "evalset" / "second_annotations.jsonl"
    if not second.exists():
        return  # 第二标注尚未录入时不强校验
    sys.path.insert(0, str(ROOT_DIR / "scripts"))
    from inter_annotator_agreement import krippendorff_alpha, load_labels, span_agreement

    a, b = load_labels(holdout), load_labels(second)
    iaa, span = krippendorff_alpha(a, b), span_agreement(a, b)
    assert iaa["alpha"] is not None and iaa["alpha"] >= 0.8
    assert span["overlap_rate"] >= 0.9
