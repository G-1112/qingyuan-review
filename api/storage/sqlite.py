"""SQLite 后端：标准库 sqlite3，WAL 模式 + threading.Lock，为多实例部署兜底。

报告与任务元数据各一张表；报告 payload 列存与 jsonfs 完全相同的信封文本
（加密/解密复用 api.storage.base，避免两份实现漂移）。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from api.ratelimit import audit_log
from api.schemas import Report
from api.storage.base import (
    REPORT_ID_RE,
    ReportMemCache,
    backfill_evidence_fields,
    open_envelope,
    owner_allowed,
    seal_envelope,
)


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


class SqliteReportStore:
    """报告表：report_id / owner / payload（信封文本）/ created。"""

    def __init__(self, db_path: Path, max_mem: int = 256, max_disk: int = 1000) -> None:
        self._lock = threading.Lock()
        self._conn = _connect(db_path)
        self._max_disk = max_disk
        self._cache = ReportMemCache(max_mem)
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS reports ("
                "report_id TEXT PRIMARY KEY, "
                "owner TEXT NOT NULL DEFAULT '', "
                "payload TEXT NOT NULL, "
                "created REAL NOT NULL)"
            )
            self._conn.commit()

    def save(self, report: Report, owner: str = "") -> None:
        self._cache.put(report, owner)
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT OR REPLACE INTO reports (report_id, owner, payload, created) "
                    "VALUES (?, ?, ?, ?)",
                    (report.report_id, owner, seal_envelope(report, owner), time.time()),
                )
                # 保留上限：超出后按写入时间清理最旧记录（等价于磁盘清理）
                total = self._conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
                excess = total - self._max_disk
                if excess > 0:
                    self._conn.execute(
                        "DELETE FROM reports WHERE report_id IN ("
                        "SELECT report_id FROM reports ORDER BY created ASC, rowid ASC LIMIT ?)",
                        (excess,),
                    )
                self._conn.commit()
        except sqlite3.Error as exc:
            # 磁盘失败不影响内存可用，但必须留痕：静默 pass 会让部署方误以为已持久化
            audit_log("sqlite_write_failed", table="reports", error=str(exc)[:200])

    def get(self, report_id: str, owner: str = "") -> Report | None:
        if not REPORT_ID_RE.fullmatch(report_id or ""):
            return None
        hit = self._cache.lookup(report_id)
        if hit is not None:
            report, stored_owner = hit
            if not owner_allowed(stored_owner, owner):
                return None
            return report
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT payload FROM reports WHERE report_id = ?", (report_id,)
                ).fetchone()
        except sqlite3.Error as exc:
            audit_log("sqlite_read_failed", table="reports", error=str(exc)[:200])
            return None
        if row is None:
            return None
        try:
            opened = open_envelope(str(row[0]))
            if opened is None:
                return None
            stored_owner, data = opened
            if not owner_allowed(stored_owner, owner):
                return None
            report = backfill_evidence_fields(Report.model_validate(data))
            self._cache.put(report, stored_owner, trim=False)
            return report
        except (ValueError, TypeError):
            return None

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error as exc:
                audit_log("sqlite_close_failed", table="reports", error=str(exc)[:200])


class SqliteJobMeta:
    """任务元数据表：job_id / payload（公开字段 JSON）/ created。"""

    def __init__(self, db_path: Path) -> None:
        self._lock = threading.Lock()
        self._conn = _connect(db_path)
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS jobs ("
                "job_id TEXT PRIMARY KEY, "
                "payload TEXT NOT NULL, "
                "created REAL NOT NULL)"
            )
            self._conn.commit()

    def persist(self, payload: dict) -> None:
        try:
            created = float(payload.get("created", time.time()))
        except (TypeError, ValueError):
            created = time.time()
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT OR REPLACE INTO jobs (job_id, payload, created) VALUES (?, ?, ?)",
                    (
                        str(payload["job_id"]),
                        json.dumps(payload, ensure_ascii=False),
                        created,
                    ),
                )
                self._conn.commit()
        except (sqlite3.Error, KeyError, TypeError) as exc:
            audit_log("sqlite_write_failed", table="jobs", error=str(exc)[:200])

    def load_all(self) -> list[dict]:
        try:
            with self._lock:
                rows = self._conn.execute("SELECT payload FROM jobs").fetchall()
        except sqlite3.Error as exc:
            audit_log("sqlite_read_failed", table="jobs", error=str(exc)[:200])
            return []
        out: list[dict] = []
        for (text,) in rows:
            try:
                data = json.loads(text)
            except ValueError:
                continue
            if isinstance(data, dict):
                out.append(data)
        return out

    def delete(self, job_id: str) -> None:
        try:
            with self._lock:
                self._conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
                self._conn.commit()
        except sqlite3.Error as exc:
            audit_log("sqlite_delete_failed", table="jobs", error=str(exc)[:200])

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error as exc:
                audit_log("sqlite_close_failed", table="jobs", error=str(exc)[:200])
