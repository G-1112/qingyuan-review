"""存储后端接口与共享逻辑（加密信封、旧版回填、内存缓存）。

jsonfs / sqlite 两个后端共用这里的加密与回填实现，避免两份逻辑漂移。
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken

from api.config import get_settings
from api.schemas import Report

# report_id 由 pipeline 生成（uuid4().hex[:12]）；只接受十六进制，
# 防止 "../x" 之类的路径穿越读取 reports 目录之外的文件。
REPORT_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def fernet_from_settings() -> Fernet | None:
    """报告静态加密：优先 REPORT_SECRET，其次访问口令；本地无口令时明文。"""
    s = get_settings()
    secret = (s.report_secret or s.review_access_code).strip()
    if not secret:
        return None
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def seal_envelope(report: Report, owner: str) -> str:
    """把报告序列化为落盘信封文本（有密钥时加密，否则明文 v2 结构）。"""
    raw = report.model_dump_json()
    cipher = fernet_from_settings()
    if cipher is not None:
        payload = {"v": 2, "owner": owner, "enc": cipher.encrypt(raw.encode("utf-8")).decode()}
    else:
        payload = {"v": 2, "owner": owner, "report": json.loads(raw)}
    return json.dumps(payload, ensure_ascii=False)


def open_envelope(text: str) -> tuple[str, dict] | None:
    """解析落盘信封，返回 (owner, 报告数据)；无法解析/解密时返回 None。

    兼容三种历史形态：加密信封（enc）、v2 明文信封（report）、旧版扁平 JSON。
    """
    try:
        payload = json.loads(text)
        stored_owner = str(payload.get("owner", "")) if isinstance(payload, dict) else ""
        if "enc" in payload:
            cipher = fernet_from_settings()
            if cipher is None:
                return None
            raw = cipher.decrypt(str(payload["enc"]).encode("utf-8")).decode("utf-8")
            data = json.loads(raw)
        elif "report" in payload:
            data = payload["report"]
        else:
            data = payload  # 兼容旧版扁平 JSON
    except (ValueError, TypeError, InvalidToken):
        return None
    return stored_owner, data


def backfill_evidence_fields(report: Report) -> Report:
    """兼容旧版报告 JSON：补齐 basis / basis_kind 与依据可验证率。"""
    for f in report.findings:
        if not f.basis and f.rule_id:
            f.basis = f.rule_id
        if not f.basis_kind:
            if f.rule_id and (f.rule_id.startswith("FMT-") or f.rule_id.startswith("NUM-")):
                f.basis_kind = "format"
            elif f.rule_id:
                f.basis_kind = "rule"
            elif f.basis:
                f.basis_kind = "corpus"
    if report.findings and report.stats.basis_coverage == 0.0:
        verified = sum(1 for f in report.findings if f.basis_quote and (f.basis or f.rule_id))
        report.stats.basis_coverage = round(verified / len(report.findings), 4)
    return report


def owner_allowed(stored_owner: str, owner: str) -> bool:
    """归属校验：报告无 owner（匿名/旧数据）时任何人可读，否则必须匹配。"""
    return not stored_owner or owner == stored_owner


class ReportMemCache:
    """报告内存缓存：save 路径超过上限时淘汰最早写入（磁盘可按需回读）。"""

    def __init__(self, max_entries: int) -> None:
        self.max_entries = max_entries
        self._mem: dict[str, Report] = {}
        self._owners: dict[str, str] = {}

    def put(self, report: Report, owner: str, *, trim: bool = True) -> None:
        self._mem[report.report_id] = report
        self._owners[report.report_id] = owner
        if trim:
            while len(self._mem) > self.max_entries:
                old = next(iter(self._mem))
                self._mem.pop(old)
                self._owners.pop(old, None)

    def lookup(self, report_id: str) -> tuple[Report, str] | None:
        if report_id not in self._mem:
            return None
        return self._mem[report_id], self._owners.get(report_id, "")


class ReportStoreBackend(Protocol):
    """报告存储后端：save/get 语义与历史 ReportStore 一致。"""

    def save(self, report: Report, owner: str = "") -> None: ...

    def get(self, report_id: str, owner: str = "") -> Report | None: ...

    def close(self) -> None: ...


class JobMetaBackend(Protocol):
    """任务元数据后端：只持久化可序列化字典，asyncio.Task/Event 仍驻内存。"""

    def persist(self, payload: dict) -> None: ...

    def load_all(self) -> list[dict]: ...

    def delete(self, job_id: str) -> None: ...

    def close(self) -> None: ...
