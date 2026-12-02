"""存储后端测试：SQLite 关键路径 + jsonfs 旧版兼容（jsonfs 其余行为由既有测试覆盖）。"""

from __future__ import annotations

import json
import sqlite3

from api.config import get_settings
from api.jobs import JobStore
from api.schemas import Finding, Paragraph, Report, ReviewStats
from api.storage.jsonfs import JsonFsJobMeta, JsonFsReportStore
from api.storage.sqlite import SqliteJobMeta, SqliteReportStore


def _report(report_id: str, text: str = "内容", with_finding: bool = False) -> Report:
    findings = []
    if with_finding:
        findings = [
            Finding(
                para_idx=0, start=0, end=2, text="迫使", severity="B",
                source="rule", rule_id="CW-001", basis_quote="“迫不及待”为规范词形",
            )
        ]
    return Report(
        report_id=report_id,
        filename="a.txt",
        file_type="txt",
        created_at="2026-11-30T00:00:00",
        llm_mode="offline",
        paragraphs=[Paragraph(para_idx=0, text=text)],
        findings=findings,
        stats=ReviewStats(
            paragraphs=1,
            findings_total=len(findings),
            by_severity={"A": 0, "B": len(findings), "C": 0},
            by_category={"易错词": len(findings)} if findings else {},
            by_source={"rule": len(findings)} if findings else {},
        ),
    )


def _clear_secret(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(get_settings(), "report_secret", "")
    monkeypatch.setattr(get_settings(), "review_access_code", "")


# ---- SQLite 报告后端 ----


def test_sqlite_report_roundtrip_plaintext(tmp_path, monkeypatch):
    _clear_secret(monkeypatch)
    db = tmp_path / "store.db"
    store = SqliteReportStore(db)
    store.save(_report("aaaaaaaaaaa1", text="明文稿件内容"), owner="c:alice")

    # 无密钥时 payload 为明文信封
    raw = sqlite3.connect(str(db)).execute(
        "SELECT payload FROM reports WHERE report_id = 'aaaaaaaaaaa1'"
    ).fetchone()[0]
    assert "明文稿件内容" in raw
    assert "report" in json.loads(raw)

    # 新实例强制走数据库回读路径
    other = SqliteReportStore(db)
    got = other.get("aaaaaaaaaaa1", owner="c:alice")
    assert got is not None
    assert got.paragraphs[0].text == "明文稿件内容"
    assert other.get("aaaaaaaaaaa1", owner="c:bob") is None  # 归属隔离
    store.close()
    other.close()


def test_sqlite_report_roundtrip_encrypted(tmp_path, monkeypatch):
    _clear_secret(monkeypatch)
    monkeypatch.setattr(get_settings(), "review_access_code", "test-secret")
    db = tmp_path / "store.db"
    store = SqliteReportStore(db)
    store.save(_report("bbbbbbbbbbb2", text="机密稿件内容"), owner="c:alice")

    raw = sqlite3.connect(str(db)).execute(
        "SELECT payload FROM reports WHERE report_id = 'bbbbbbbbbbb2'"
    ).fetchone()[0]
    assert "机密稿件内容" not in raw
    assert "enc" in json.loads(raw)

    other = SqliteReportStore(db)
    got = other.get("bbbbbbbbbbb2", owner="c:alice")
    assert got is not None
    assert got.paragraphs[0].text == "机密稿件内容"
    store.close()
    other.close()

    # 密钥丢失后无法解密，读取返回 None（与 jsonfs 行为一致）
    monkeypatch.setattr(get_settings(), "review_access_code", "")
    third = SqliteReportStore(db)
    assert third.get("bbbbbbbbbbb2", owner="c:alice") is None
    third.close()


def test_sqlite_report_id_path_traversal_rejected(tmp_path):
    store = SqliteReportStore(tmp_path / "store.db")
    assert store.get("../secret") is None
    assert store.get("..%2Fsecret") is None
    assert store.get("not-a-report-id") is None
    store.close()


def test_sqlite_disk_cap_prunes_oldest(tmp_path, monkeypatch):
    _clear_secret(monkeypatch)
    db = tmp_path / "store.db"
    store = SqliteReportStore(db, max_disk=2)
    for i in range(3):
        store.save(_report(f"{i:012x}"))
    rows = {
        r[0]
        for r in sqlite3.connect(str(db)).execute("SELECT report_id FROM reports").fetchall()
    }
    assert rows == {"000000000001", "000000000002"}  # 最旧的 000000000000 被清理
    store.close()


# ---- jsonfs 旧版扁平 JSON 兼容 ----


def test_jsonfs_reads_legacy_flat_report(tmp_path, monkeypatch):
    _clear_secret(monkeypatch)
    legacy = _report("ccccccccccc3", with_finding=True).model_dump()
    (tmp_path / "ccccccccccc3.json").write_text(
        json.dumps(legacy, ensure_ascii=False), encoding="utf-8"
    )
    store = JsonFsReportStore(tmp_path)
    got = store.get("ccccccccccc3")
    assert got is not None
    # 旧版数据缺 basis 字段，读取时回填
    assert got.findings[0].basis == "CW-001"
    assert got.findings[0].basis_kind == "rule"
    assert got.stats.basis_coverage == 1.0


# ---- 任务元数据后端 ----


def test_sqlite_job_meta_restart_marks_interrupted(tmp_path):
    db = tmp_path / "store.db"
    meta1 = SqliteJobMeta(db)
    first = JobStore(meta_backend=meta1)
    job = first.create("c:alice", "restart.txt")
    job.status = "running"
    first._persist(job)

    # 模拟进程重启：新后端实例 + 新 JobStore 从同一数据库加载
    meta2 = SqliteJobMeta(db)
    second = JobStore(meta_backend=meta2)
    restored = second.get(job.job_id, "c:alice")
    assert restored is not None
    assert restored.status == "error"
    assert "重启" in restored.error
    assert restored.stage == "已中断"
    meta1.close()
    meta2.close()


def test_sqlite_job_meta_persist_and_delete(tmp_path):
    meta = SqliteJobMeta(tmp_path / "store.db")
    store = JobStore(meta_backend=meta)
    job = store.create("c:alice", "a.txt")
    job.status = "done"
    store._persist(job)

    loaded = meta.load_all()
    assert len(loaded) == 1
    assert loaded[0]["job_id"] == job.job_id
    assert loaded[0]["status"] == "done"
    assert loaded[0]["owner"] == "c:alice"

    meta.delete(job.job_id)
    assert meta.load_all() == []
    meta.close()


def test_jsonfs_job_meta_roundtrip(tmp_path):
    meta = JsonFsJobMeta(lambda: tmp_path)
    store = JobStore(meta_backend=meta)
    job = store.create("c:alice", "b.txt")
    store._persist(job)
    assert (tmp_path / f"{job.job_id}.json").is_file()

    loaded = JsonFsJobMeta(lambda: tmp_path).load_all()
    assert [d["job_id"] for d in loaded] == [job.job_id]

    meta.delete(job.job_id)
    assert not (tmp_path / f"{job.job_id}.json").exists()
