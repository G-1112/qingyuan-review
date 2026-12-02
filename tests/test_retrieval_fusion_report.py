"""检索器 / 融合 / 报告测试。"""

from __future__ import annotations

from api.fusion import fuse
from api.report import build_report, export_markdown
from api.retrieval.tfidf import CorpusRetriever
from api.schemas import Finding, Paragraph


def test_retriever_relevance():
    r = CorpusRetriever()
    hits = r.search_text("概数 中间 顿号", top_k=3)
    assert hits, "应有命中"
    assert any(h.id in {"GB-02", "NUM-03"} for h in hits)


def test_retriever_no_crash_on_empty():
    r = CorpusRetriever()
    assert r.search("", top_k=3) == []


def _f(para, start, end, category, severity="B", source="rule"):
    return Finding(
        para_idx=para,
        start=start,
        end=end,
        text="x" * (end - start),
        category=category,
        severity=severity,
        suggestion="建议",
        source=source,
        rule_id="T-1",
    )


def test_fusion_dedup_overlap():
    rule = _f(0, 5, 10, "易错词")
    llm = _f(0, 5, 10, "词语误用", source="llm")
    merged = fuse([rule], [llm])
    assert len(merged) == 1
    assert merged[0].source == "rule"
    assert merged[0].finding_id == "F001"


def test_fusion_keeps_distinct():
    rule = _f(0, 5, 10, "易错词")
    llm = _f(0, 40, 50, "语法搭配", source="llm")
    merged = fuse([rule], [llm])
    assert len(merged) == 2


def test_report_build_and_export():
    paras = [Paragraph(para_idx=0, text="标题", is_title=True),
             Paragraph(para_idx=1, text="正文有问题的内容。")]
    fnd = [_f(1, 2, 5, "易错词")]
    report = build_report(
        "r001", "a.txt", "txt", paras, fnd,
        llm_mode="offline", llm_calls=0, elapsed_ms=5, guard_suppressed=0,
    )
    assert report.stats.findings_total == 1
    assert report.title == "标题"
    md = export_markdown(report)
    assert "清源审校报告" in md
    assert "差错清单" in md
    assert "批注全文" in md
    assert "【B｜" in md
