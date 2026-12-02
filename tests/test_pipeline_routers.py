"""离线流水线与 API 路由测试。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.config import get_settings
from api.main import app
from api.pipeline import ReviewPipeline

client = TestClient(app)


@pytest.fixture
def settings():
    return get_settings()


def test_health():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_meta_offline(settings):
    r = client.get("/api/meta")
    assert r.status_code == 200
    data = r.json()
    assert data["app"] == "清源审校"
    assert data["llm_mode"] == "offline"
    assert data["corpus_size"] > 0
    assert data["lexicon_size"] > 0


def test_offline_pipeline_finds_errors():
    import asyncio

    pipe = ReviewPipeline()
    raw = "测试稿件\n\n他迫不急待地离开了现场。".encode()
    report = asyncio.run(pipe.analyze("a.txt", raw))
    assert report.llm_mode == "offline"
    assert any(f.rule_id == "CW-001" for f in report.findings)
    assert report.stats.findings_total >= 1


def test_analyze_report_export_roundtrip():
    raw = "标题稿\n\n他迫不急待地离开了现场，好象什么都没发生。".encode()
    files = {"file": ("a.txt", raw, "text/plain")}
    r = client.post("/api/analyze", files=files)
    assert r.status_code == 200
    report_id = r.json()["report_id"]
    assert r.json()["stats"]["findings_total"] >= 1

    r2 = client.get(f"/api/report/{report_id}")
    assert r2.status_code == 200
    assert r2.json()["title"] == "标题稿"

    r3 = client.get(f"/api/report/{report_id}/export")
    assert r3.status_code == 200
    assert "清源审校报告" in r3.json()["content"]

    r4 = client.get("/api/report/nonexistent")
    assert r4.status_code == 404


def test_analyze_rejects_unsupported():
    r = client.post(
        "/api/analyze", files={"file": ("a.exe", b"MZ", "application/octet-stream")}
    )
    assert r.status_code == 400


def test_analyze_rejects_empty():
    r = client.post("/api/analyze", files={"file": ("a.txt", b"", "text/plain")})
    assert r.status_code == 400


def test_corpus_search():
    r = client.get("/api/corpus/search", params={"q": "引号 用法"})
    assert r.status_code == 200
    assert len(r.json()["results"]) >= 1


# ---- 门禁与登录 ----

def test_gate_and_login(settings):
    settings.review_access_code = "TESTCODE123"
    settings.review_username = "reviewer"
    try:
        # 无凭证 → 401
        r = client.post(
            "/api/analyze", files={"file": ("a.txt", "内容".encode(), "text/plain")}
        )
        assert r.status_code == 401
        # health/meta 豁免
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/meta").status_code == 200
        # 错误密码 → 401
        r = client.post(
            "/api/login", json={"username": "reviewer", "password": "wrong"}
        )
        assert r.status_code == 401
        # 正确登录 → token
        r = client.post(
            "/api/login", json={"username": "reviewer", "password": "TESTCODE123"}
        )
        assert r.status_code == 200
        token = r.json()["token"]
        assert token
        # 会话令牌可过门禁
        r = client.post(
            "/api/analyze",
            files={"file": ("a.txt", "他迫不急待。".encode(), "text/plain")},
            headers={"X-Review-Session": token},
        )
        assert r.status_code == 200
        # ?code= 直链可过门禁
        r = client.get("/api/corpus/search", params={"q": "标点", "code": "TESTCODE123"})
        assert r.status_code == 200
        # 篡改令牌被拒
        r = client.post(
            "/api/analyze",
            files={"file": ("a.txt", b"x", "text/plain")},
            headers={"X-Review-Session": token[:-4] + "beef"},
        )
        assert r.status_code == 401
        # R-S-01：门禁开启时 API Schema 不再豁免（防公网探测端点结构）
        r = client.get("/api/docs")
        assert r.status_code == 401
        r = client.get("/api/openapi.json")
        assert r.status_code == 401
        # 无门禁时 docs 可访问（本地开发）
    finally:
        settings.review_access_code = ""
    r = client.get("/api/docs")
    assert r.status_code == 200
