"""R5 测试：docx 双导出（报告/自动修正稿）、build_revised changes 追踪、端点 fmt。"""

from __future__ import annotations

import io

from api.config import get_settings
from api.parsers.document import parse_document
from api.revise import build_revised
from api.rules.engine import RuleEngine
from api.schemas import Finding, Paragraph
from tests.test_pipeline_routers import client  # 复用带门禁重置的 TestClient


def _mk_paras():
    return [
        Paragraph(para_idx=0, text="测试稿件标题", is_title=True),
        Paragraph(para_idx=1, text="他迫不急待地跑出门，房间里很干躁。"),
    ]


def _run(text: str):
    eng = RuleEngine()
    paras = parse_document("t.txt", text.encode("utf-8"))
    fnd, sup = eng.check(paras)
    return eng, fnd, sup, paras


def test_build_revised_changes_track():
    _, findings, _, paras = _run("他迫不急待地跑出门。")
    texts, applied, changes = build_revised(paras, findings)
    assert applied == 1
    assert len(changes) == 1
    c = changes[0]
    assert c["from"] == "迫不急待"
    assert c["to"] == "迫不及待"
    assert texts[0][c["start"] : c["end"]] == "迫不及待"


def test_export_docx_roundtrip():
    """报告 docx：标题、差错表格行数、批注彩色 run 均应存在。"""
    from docx import Document

    from api.report import build_report, export_docx

    paras = _mk_paras()
    findings = [
        Finding(
            para_idx=1, start=1, end=5, text="迫不急待", category="易错词",
            severity="B", suggestion="改为迫不及待", source="rule", rule_id="CW-001",
            replace_with="迫不及待",
        )
    ]
    report = build_report(
        "rt01", "a.txt", "txt", paras, findings,
        llm_mode="offline", llm_calls=0, elapsed_ms=5,
        guard_suppressed=0, agent_trajectory=[], auto_fixable=1,
    )
    data = export_docx(report)
    doc = Document(io.BytesIO(data))
    texts = [p.text for p in doc.paragraphs]
    assert any("清源审校报告" in t for t in texts)
    assert any("一、差错清单" in t for t in texts)
    # 表格：1 表头行 + 1 发现行
    assert len(doc.tables) == 1 and len(doc.tables[0].rows) == 2
    # 批注全文含彩色标注 run（B 级橙色）
    colored = [
        r for p in doc.paragraphs for r in p.runs
        if r.font.color and r.font.color.rgb is not None and "迫不急待" in r.text
    ]
    assert colored, "批注彩色 run 缺失"


def test_revised_docx_red_mark():
    """自动修正稿 docx：修正片段应存在且为红色加粗。"""
    from docx import Document

    from api.report import revised_docx

    _, findings, _, paras = _run("第一段\n\n他迫不急待地跑出门。")
    texts, applied, changes = build_revised(paras, findings)
    assert applied == 1
    data = revised_docx("测试标题", texts, changes)
    doc = Document(io.BytesIO(data))
    red_runs = [
        r for p in doc.paragraphs for r in p.runs
        if r.font.color and r.font.color.rgb is not None and str(r.font.color.rgb) == "C00000"
    ]
    assert any("迫不及待" in r.text for r in red_runs)


def test_export_endpoints_docx():
    settings = get_settings()
    settings.review_access_code = ""
    raw = "标题稿\n\n他迫不急待地离开了现场。".encode()
    r = client.post("/api/analyze", files={"file": ("a.txt", raw, "text/plain")})
    assert r.status_code == 200
    rid = r.json()["report_id"]
    r2 = client.get(f"/api/report/{rid}/export", params={"fmt": "docx"})
    assert r2.status_code == 200
    assert r2.content[:2] == b"PK"  # zip 魔数
    assert "wordprocessingml" in r2.headers.get("content-type", "")
    r3 = client.get(f"/api/report/{rid}/revised", params={"fmt": "docx"})
    assert r3.status_code == 200 and r3.content[:2] == b"PK"
    r4 = client.get(f"/api/report/{rid}/export", params={"fmt": "pdf"})
    assert r4.status_code == 400
