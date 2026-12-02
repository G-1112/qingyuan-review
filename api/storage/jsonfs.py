"""默认后端：内存字典 + 磁盘 JSON 文件（行为与原 store.py/jobs.py 逐条等价）。"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from api.schemas import Report
from api.storage.base import (
    REPORT_ID_RE,
    ReportMemCache,
    backfill_evidence_fields,
    open_envelope,
    owner_allowed,
    seal_envelope,
)


class JsonFsReportStore:
    """报告：内存缓存 + data/reports/*.json 双写，可选 Fernet 静态加密。"""

    def __init__(self, reports_dir: Path, max_mem: int = 256, max_disk: int = 1000) -> None:
        self._dir = reports_dir
        self._max_disk = max_disk
        self._cache = ReportMemCache(max_mem)

    def _persist(self, report: Report, owner: str) -> None:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            path = self._dir / f"{report.report_id}.json"
            path.write_text(seal_envelope(report, owner), encoding="utf-8")
        except OSError:
            pass  # 磁盘失败不影响内存可用

    def _prune_disk(self) -> None:
        """磁盘保留上限：按修改时间清理最旧的报告，防止被刷盘写满。"""
        try:
            files = sorted(self._dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
            for old in files[: max(0, len(files) - self._max_disk)]:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    def save(self, report: Report, owner: str = "") -> None:
        self._cache.put(report, owner)
        self._persist(report, owner)
        self._prune_disk()

    def get(self, report_id: str, owner: str = "") -> Report | None:
        if not REPORT_ID_RE.fullmatch(report_id or ""):
            return None
        hit = self._cache.lookup(report_id)
        if hit is not None:
            report, stored_owner = hit
            if not owner_allowed(stored_owner, owner):
                return None
            return report
        path = self._dir / f"{report_id}.json"
        if path.is_file():
            try:
                opened = open_envelope(path.read_text(encoding="utf-8"))
                if opened is None:
                    return None
                stored_owner, data = opened
                if not owner_allowed(stored_owner, owner):
                    return None
                report = backfill_evidence_fields(Report.model_validate(data))
                self._cache.put(report, stored_owner, trim=False)
                return report
            except (OSError, ValueError, TypeError):
                return None
        return None

    def close(self) -> None:
        """无资源需要释放（接口对齐 sqlite 后端）。"""


class JsonFsJobMeta:
    """任务元数据：每任务一个 JSON 文件；目录由调用方动态提供。"""

    def __init__(self, dir_getter: Callable[[], Path]) -> None:
        # dir_getter 延迟取值：测试可在构造后改挂目录，行为与原 self.dir 一致
        self._dir_getter = dir_getter

    def persist(self, payload: dict) -> None:
        try:
            directory = self._dir_getter()
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"{payload['job_id']}.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass

    def load_all(self) -> list[dict]:
        out: list[dict] = []
        try:
            directory = self._dir_getter()
            directory.mkdir(parents=True, exist_ok=True)
            for path in directory.glob("*.json"):
                try:
                    out.append(json.loads(path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        except OSError:
            pass
        return out

    def delete(self, job_id: str) -> None:
        try:
            (self._dir_getter() / f"{job_id}.json").unlink(missing_ok=True)
        except OSError:
            pass

    def close(self) -> None:
        """无资源需要释放（接口对齐 sqlite 后端）。"""
