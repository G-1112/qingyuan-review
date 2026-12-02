"""R15 接口边界分支覆盖：上传校验、任务端点、批量错误路径。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import app


def _client() -> TestClient:
    return TestClient(app)


def test_analyze_rejects_unsupported_suffix():
    r = _client().post(
        "/api/analyze", files={"file": ("bad.exe", b"hello", "application/octet-stream")}
    )
    assert r.status_code == 400
    assert "不支持的文件类型" in r.json()["detail"]


def test_analyze_async_rejects_unsupported_suffix():
    r = _client().post(
        "/api/analyze_async", files={"file": ("bad.exe", b"hello", "application/octet-stream")}
    )
    assert r.status_code == 400


def test_analyze_sample_async_validates_id():
    c = _client()
    assert c.post("/api/analyze_sample_async", json={"sample_id": "bad id"}).status_code == 400
    assert c.post("/api/analyze_sample_async", json={"sample_id": "S99"}).status_code == 404


def test_job_endpoints_404_for_unknown_id():
    c = _client()
    assert c.get("/api/jobs/deadbeef1234").status_code == 404
    assert c.post("/api/jobs/deadbeef1234/cancel").status_code == 404
    assert c.get("/api/jobs/deadbeef1234/events").status_code == 404


def test_batch_rejects_too_many_files():
    files = [("files", (f"f{i}.txt", b"hello", "text/plain")) for i in range(6)]
    r = _client().post("/api/analyze_batch", files=files)
    assert r.status_code == 400


def test_batch_rejects_empty_files():
    # FastAPI 对必填文件列表先做 schema 校验，返回 422；服务端 400 分支为防御性兜底
    r = _client().post("/api/analyze_batch", files=[])
    assert r.status_code == 422


def test_batch_async_rejects_empty_files():
    r = _client().post("/api/analyze_batch_async", files=[])
    assert r.status_code == 422


def test_batch_reports_unsupported_file_as_item_error():
    r = _client().post(
        "/api/analyze_batch",
        files=[("files", ("bad.exe", b"hello", "application/octet-stream"))],
    )
    assert r.status_code == 200
    item = r.json()["results"][0]
    assert item["status"] == "error"
    assert "不支持的文件类型" in item["error"]


def test_batch_async_rejects_unsupported_file():
    r = _client().post(
        "/api/analyze_batch_async",
        files=[("files", ("bad.exe", b"hello", "application/octet-stream"))],
    )
    assert r.status_code == 400


def test_admin_metrics_requires_admin(monkeypatch):
    from api.ratelimit import issue_session_token

    token, _ = issue_session_token("judge", "reviewer")
    r = _client().get("/api/admin/metrics", headers={"x-review-session": token})
    assert r.status_code == 403


def test_report_chat_validates_question():
    r = _client().post("/api/report/deadbeef1234/chat", json={"question": ""})
    assert r.status_code in {400, 404}
