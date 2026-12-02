"""依据证据链与安全加固的回归测试（离线，不消耗词元）。"""

from __future__ import annotations

import asyncio
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from api.evidence import FORMAT_RULES, get_evidence, rule_evidence_ids
from api.main import app
from api.parsers import document as document_parser
from api.pipeline import ReviewPipeline
from api.rules.engine import RuleEngine
from api.schemas import Finding, Paragraph, Report, ReviewStats
from api.store import _backfill_evidence_fields, report_store

client = TestClient(app)


def test_all_rule_outputs_have_queryable_evidence():
    text = "他迫不急待地离开了！！评委会介绍，南朝鲜交流队获得金奖，报名截止3月15日。"
    findings, _ = RuleEngine().check([Paragraph(para_idx=0, text=text)])
    assert findings
    known = rule_evidence_ids()
    for f in findings:
        assert f.basis, f"规则发现缺少依据 id: {f.rule_id} {f.text}"
        assert f.basis_kind in {"rule", "format"}
        assert f.basis in known
        record = get_evidence("rule", f.basis)
        assert record is not None, f"依据不可查询: {f.basis}"
        assert record["source"]


def test_format_rules_are_documented():
    # 规则引擎可能输出的内置格式规则必须都有依据记录，防止后续新增规则漏登记
    assert {"FMT-001", "FMT-009", "NUM-05"} <= set(FORMAT_RULES)
    for rule_id, meta in FORMAT_RULES.items():
        assert meta["source"]
        assert meta["text"]


def test_evidence_api_roundtrip():
    r = client.get("/api/evidence/rule/BT-001")
    assert r.status_code == 200
    data = r.json()
    assert data["kind"] == "rule"
    assert data["title"] == "南朝鲜"
    assert data["source"]

    r = client.get("/api/evidence/format/FMT-001")
    assert r.status_code == 200
    assert r.json()["kind"] == "format"

    r = client.get("/api/evidence/corpus/GB-01")
    assert r.status_code == 200
    assert r.json()["kind"] == "corpus"

    assert client.get("/api/evidence/rule/NOT-EXIST").status_code == 404
    assert client.get("/api/evidence/unknown/BT-001").status_code == 404


def test_basis_coverage_and_basis_kind_in_pipeline():
    pipe = ReviewPipeline()
    raw = "测试稿件\n\n他迫不急待地离开了现场，南朝鲜交流队获得金奖！！".encode()
    report = asyncio.run(pipe.analyze("coverage.txt", raw))
    assert report.findings
    assert report.stats.basis_coverage == 1.0
    for f in report.findings:
        assert f.basis_kind in {"rule", "format"}
    assert any(f.basis_kind == "format" for f in report.findings)


def test_old_report_backfill_keeps_evidence_clickable():
    old = Report(
        report_id="0123456789ab",
        filename="old.txt",
        file_type="txt",
        created_at="2026-11-01T00:00:00",
        llm_mode="offline",
        paragraphs=[Paragraph(para_idx=0, text="他迫不急待地离开。")],
        findings=[
            Finding(
                finding_id="F001",
                para_idx=0,
                start=1,
                end=5,
                text="迫不急待",
                category="易错词",
                severity="B",
                basis_quote="公开常见编校差错对照表（整理稿）",
                rule_id="CW-001",
                source="rule",
            )
        ],
        stats=ReviewStats(
            paragraphs=1,
            findings_total=1,
            by_severity={"A": 0, "B": 1, "C": 0},
            by_category={"易错词": 1},
            by_source={"rule": 1},
        ),
    )
    fixed = _backfill_evidence_fields(old)
    assert fixed.findings[0].basis == "CW-001"
    assert fixed.findings[0].basis_kind == "rule"
    assert fixed.stats.basis_coverage == 1.0


def test_report_id_path_traversal_rejected(tmp_path):
    assert report_store.get("../secret") is None
    assert report_store.get("..%2Fsecret") is None
    assert report_store.get("not-a-report-id") is None


def test_security_headers_present():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"


def test_docx_zip_entry_guard(monkeypatch):
    monkeypatch.setattr(document_parser, "MAX_DOCX_ENTRIES", 2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.xml", "x")
        zf.writestr("b.xml", "x")
        zf.writestr("c.xml", "x")
    with pytest.raises(ValueError, match="条目过多"):
        document_parser.parse_docx(buf.getvalue())


def test_docx_zip_size_guard(monkeypatch):
    monkeypatch.setattr(document_parser, "MAX_DOCX_UNCOMPRESSED", 10)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "x" * 1000)
    with pytest.raises(ValueError, match="50MB"):
        document_parser.parse_docx(buf.getvalue())
