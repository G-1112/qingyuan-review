"""报告存储门面：按 STORE_BACKEND 选择后端（默认 json，行为不变）。

后端实现见 api/storage/：base 定义接口与共享加密逻辑，jsonfs 为默认
"内存 + 磁盘 JSON" 后端，sqlite 为多实例部署兜底（data/store.db）。
"""

from __future__ import annotations

from api.config import DATA_DIR, get_settings
from api.schemas import Report
from api.storage.base import (
    REPORT_ID_RE as _REPORT_ID_RE,
)
from api.storage.base import (
    ReportStoreBackend,
)
from api.storage.base import (
    backfill_evidence_fields as _backfill_evidence_fields,
)
from api.storage.base import (
    fernet_from_settings as _fernet,
)
from api.storage.jsonfs import JsonFsReportStore
from api.storage.sqlite import SqliteReportStore

__all__ = [
    "ReportStore",
    "report_store",
    "_REPORT_ID_RE",
    "_backfill_evidence_fields",
    "_fernet",
]

_REPORTS_DIR = DATA_DIR / "reports"

# 内存/磁盘上限仍由本模块暴露：测试可继续 monkeypatch 后构造 ReportStore() 生效。
_MAX_MEM_REPORTS = 256
_MAX_DISK_REPORTS = 1000


def _make_report_backend() -> ReportStoreBackend:
    """按配置选择后端；模块级常量在此读取，monkeypatch 后构造即生效。"""
    if get_settings().store_backend == "sqlite":
        return SqliteReportStore(
            DATA_DIR / "store.db", max_mem=_MAX_MEM_REPORTS, max_disk=_MAX_DISK_REPORTS
        )
    return JsonFsReportStore(_REPORTS_DIR, max_mem=_MAX_MEM_REPORTS, max_disk=_MAX_DISK_REPORTS)


class ReportStore:
    """报告存储：接口与原实现一致（save/get），磁盘行为委托给后端。"""

    def __init__(self, backend: ReportStoreBackend | None = None) -> None:
        self._backend = backend if backend is not None else _make_report_backend()

    def save(self, report: Report, owner: str = "") -> None:
        self._backend.save(report, owner)

    def get(self, report_id: str, owner: str = "") -> Report | None:
        return self._backend.get(report_id, owner)

    def close(self) -> None:
        """释放后端连接（由应用 lifespan 在关闭时调用）。"""
        closer = getattr(self._backend, "close", None)
        if callable(closer):
            closer()


report_store = ReportStore()
