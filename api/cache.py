"""相同稿件的内容缓存（进程内、TTL、按内容哈希）。

只缓存“正常完成且无语义层失败”的报告；命中时克隆新 report_id，
避免把上一份报告的所有者/时间戳直接复用。
"""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict

from api.config import DATA_DIR, get_settings
from api.schemas import Report

_CACHE_VERSION = "r15"


class ReportCache:
    def __init__(self, max_items: int = 32, ttl_seconds: int = 3600) -> None:
        self._items: OrderedDict[str, tuple[float, Report]] = OrderedDict()
        self.max_items = max_items
        self.ttl = ttl_seconds
        self.hits = 0
        self.misses = 0

    @staticmethod
    def data_version() -> str:
        """词库/语料文件变化时自动失效，避免缓存返回旧规则下的结论。"""
        h = hashlib.sha256()
        files = sorted(DATA_DIR.glob("lexicon/*.json")) + sorted(DATA_DIR.glob("corpus/*.json"))
        for path in files:
            try:
                h.update(path.name.encode())
                h.update(str(path.stat().st_mtime_ns).encode())
            except OSError:
                continue
        return h.hexdigest()[:16]

    def key(self, filename: str, raw: bytes) -> str:
        s = get_settings()
        h = hashlib.sha256()
        h.update(_CACHE_VERSION.encode())
        h.update(self.data_version().encode())
        h.update(s.llm_model.encode())
        h.update(str(s.max_paragraphs).encode())
        h.update(str(s.max_para_chars).encode())
        h.update(filename.encode("utf-8", "replace"))
        h.update(raw)
        return h.hexdigest()

    def get(self, key: str) -> Report | None:
        item = self._items.get(key)
        if item is None:
            self.misses += 1
            return None
        created, report = item
        if time.time() - created > self.ttl:
            self._items.pop(key, None)
            self.misses += 1
            return None
        self._items.move_to_end(key)
        self.hits += 1
        return report.model_copy(deep=True)

    def put(self, key: str, report: Report) -> None:
        if report.llm_mode == "degraded" or report.stats.llm_failed_paragraphs > 0:
            return
        self._items[key] = (time.time(), report.model_copy(deep=True))
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)

    def metrics(self) -> dict:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "size": len(self._items),
            "max_items": self.max_items,
            "ttl_seconds": self.ttl,
        }


report_cache = ReportCache()
