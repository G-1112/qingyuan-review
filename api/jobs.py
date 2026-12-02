"""轻量异步审校任务：内存 job + 进度 + 取消。

只用于单进程演示；进程重启后任务丢失，报告仍落盘。同步端点保持不变。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from api.config import DATA_DIR, get_settings
from api.llm.client import LLMBudgetExceeded
from api.pipeline import ReviewPipeline
from api.ratelimit import audit_log
from api.storage.base import JobMetaBackend
from api.storage.jsonfs import JsonFsJobMeta
from api.storage.sqlite import SqliteJobMeta
from api.store import report_store


class JobCancelled(Exception):
    """用户取消任务。"""


@dataclass
class Job:
    job_id: str
    owner: str
    filename: str
    status: str = "queued"  # queued / running / done / partial / error / cancelled
    progress: int = 0
    stage: str = "排队"
    report_id: str = ""
    error: str = ""
    items: list[dict] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None

    def public(self) -> dict:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "progress": self.progress,
            "stage": self.stage,
            "filename": self.filename,
            "report_id": self.report_id,
            "error": self.error,
            "items": self.items,
        }


def _make_job_meta_backend(dir_getter: Callable[[], Path]) -> JobMetaBackend:
    """按 STORE_BACKEND 选择任务元数据后端；json 模式目录由 JobStore.dir 动态提供。"""
    if get_settings().store_backend == "sqlite":
        return SqliteJobMeta(DATA_DIR / "store.db")
    return JsonFsJobMeta(dir_getter)


class JobStore:
    def __init__(
        self,
        max_jobs: int = 200,
        ttl_seconds: int = 3600,
        max_concurrent: int = 2,
        meta_backend: JobMetaBackend | None = None,
    ) -> None:
        self._jobs: dict[str, Job] = {}
        self.max_jobs = max_jobs
        self.ttl = ttl_seconds
        self._sem = asyncio.Semaphore(max(1, max_concurrent))
        self.dir = DATA_DIR / "jobs"
        self._meta = (
            meta_backend if meta_backend is not None else _make_job_meta_backend(lambda: self.dir)
        )
        self._load()

    def create(self, owner: str, filename: str) -> Job:
        self._prune()
        job = Job(job_id=uuid.uuid4().hex[:12], owner=owner, filename=filename)
        self._jobs[job.job_id] = job
        self._persist(job)
        while len(self._jobs) > self.max_jobs:
            old = next(iter(self._jobs))
            if self._jobs[old].status in {"done", "partial", "error", "cancelled"}:
                self._jobs.pop(old)
            else:
                break
        return job

    def active_count(self, owner: str | None = None) -> int:
        return sum(
            1
            for job in self._jobs.values()
            if job.status in {"queued", "running"}
            and (owner is None or job.owner == owner)
        )

    def _persist(self, job: Job) -> None:
        self._meta.persist({**job.public(), "created": job.created, "owner": job.owner})

    def _load(self) -> None:
        """重启后把未完成任务标成中断，避免前端永远轮询 running。"""
        for data in self._meta.load_all():
            try:
                job = Job(
                    job_id=str(data["job_id"]),
                    owner=str(data.get("owner", "")),
                    filename=str(data.get("filename", "")),
                    status=str(data.get("status", "error")),
                    progress=int(data.get("progress", 0)),
                    stage=str(data.get("stage", "")),
                    report_id=str(data.get("report_id", "")),
                    error=str(data.get("error", "")),
                    items=list(data.get("items", [])),
                    created=float(data.get("created", time.time())),
                )
            except (ValueError, KeyError, TypeError):
                continue
            if job.status in {"queued", "running"}:
                job.status = "error"
                job.error = "服务重启，任务已中断"
                job.stage = "已中断"
                self._persist(job)
            self._jobs[job.job_id] = job

    def metrics(self) -> dict:
        counts = {"queued": 0, "running": 0, "done": 0, "error": 0, "cancelled": 0, "partial": 0}
        for job in self._jobs.values():
            counts[job.status] = counts.get(job.status, 0) + 1
        return {"active": self.active_count(), **counts, "total": len(self._jobs)}

    def close(self) -> None:
        """释放任务元数据后端连接（由应用 lifespan 在关闭时调用）。"""
        closer = getattr(self._meta, "close", None)
        if callable(closer):
            closer()

    def get(self, job_id: str, owner: str) -> Job | None:
        job = self._jobs.get(job_id)
        if job is None or job.owner != owner:
            return None
        return job

    def start(
        self, job: Job, pipeline: ReviewPipeline, raw: bytes, use_cache: bool = True
    ) -> None:
        self._persist(job)
        audit_log("job_created", job=job.job_id, filename=job.filename)
        job.task = asyncio.create_task(self._run(job, pipeline, raw, use_cache))

    async def _run(
        self, job: Job, pipeline: ReviewPipeline, raw: bytes, use_cache: bool = True
    ) -> None:
        try:
            async with self._sem:
                job.status = "running"

                def progress(pct: int, stage: str) -> None:
                    if job.cancel_event.is_set():
                        raise JobCancelled
                    job.progress = pct
                    job.stage = stage

                report = await pipeline.analyze(
                    job.filename, raw, progress=progress, use_cache=use_cache
                )
                if job.cancel_event.is_set():
                    raise JobCancelled
                report_store.save(report, job.owner)
                job.report_id = report.report_id
                job.progress = 100
                job.stage = "完成"
                job.status = "done"
                self._persist(job)
                audit_log("job_done", job=job.job_id, report=job.report_id)
        except JobCancelled:
            job.status = "cancelled"
            job.stage = "已取消"
        except asyncio.CancelledError:
            job.status = "cancelled"
            job.stage = "已取消"
        except LLMBudgetExceeded:
            job.status = "error"
            job.error = "LLM 日配额已用尽；可稍后重试或改用离线模式"
        except Exception:  # noqa: BLE001
            job.status = "error"
            audit_log("job_error", job=job.job_id)
            job.error = "审校失败，请稍后重试"
        finally:
            job.task = None

    def start_batch(
        self,
        job: Job,
        pipeline: ReviewPipeline,
        files: list[tuple[str, bytes]],
    ) -> None:
        job.items = [
            {
                "filename": name,
                "status": "queued",
                "progress": 0,
                "stage": "排队",
                "report_id": "",
                "error": "",
                "findings": 0,
                "sevA": 0,
            }
            for name, _ in files
        ]
        self._persist(job)
        audit_log("job_batch_created", job=job.job_id, count=len(files))
        job.task = asyncio.create_task(self._run_batch(job, pipeline, files))

    async def _run_batch(
        self, job: Job, pipeline: ReviewPipeline, files: list[tuple[str, bytes]]
    ) -> None:
        total = max(1, len(files))
        try:
            async with self._sem:
                job.status = "running"
                job.stage = "批量审校"
                for idx, (filename, raw) in enumerate(files):
                    if job.cancel_event.is_set():
                        raise JobCancelled
                    item = job.items[idx]
                    item["status"] = "running"
                    item["stage"] = "审校中"

                    def progress(pct: int, stage: str, idx: int = idx) -> None:
                        if job.cancel_event.is_set():
                            raise JobCancelled
                        job.items[idx]["progress"] = pct
                        job.items[idx]["stage"] = stage
                        done = sum(1 for x in job.items if x["status"] == "done")
                        partial = sum(x["progress"] for x in job.items) / 100
                        job.progress = min(99, int((done + partial) / total * 100))
                        job.stage = f"批量 {idx + 1}/{total}"

                    try:
                        report = await pipeline.analyze(
                            filename, raw, progress=progress, use_cache=True
                        )
                        if job.cancel_event.is_set():
                            raise JobCancelled
                        report_store.save(report, job.owner)
                        item.update(
                            {
                                "status": "done",
                                "progress": 100,
                                "stage": "完成",
                                "report_id": report.report_id,
                                "findings": report.stats.findings_total,
                                "sevA": report.stats.by_severity.get("A", 0),
                            }
                        )
                    except JobCancelled:
                        raise
                    except LLMBudgetExceeded:
                        item.update(
                            {
                                "status": "error",
                                "error": "LLM 日配额已用尽；可稍后重试或改用离线模式",
                            }
                        )
                        break
                    except Exception:  # noqa: BLE001
                        item.update({"status": "error", "error": "审校失败，请稍后重试"})
                    job.progress = min(99, int((idx + 1) / total * 100))

                failed = sum(1 for x in job.items if x["status"] == "error")
                if failed == 0:
                    job.status = "done"
                    job.stage = "完成"
                elif failed < len(job.items):
                    # 部分失败：整体状态必须区别于全成功，前端据此提示
                    job.status = "partial"
                    job.stage = f"完成（{failed} 篇失败）"
                else:
                    job.status = "error"
                    job.error = "全部稿件审校失败"
                    job.stage = "失败"
                job.progress = 100
                self._persist(job)
                audit_log("job_batch_done", job=job.job_id)
        except JobCancelled:
            job.status = "cancelled"
            job.stage = "已取消"
            for item in job.items:
                if item["status"] in {"queued", "running"}:
                    item["status"] = "cancelled"
            self._persist(job)
            audit_log("job_cancelled", job=job.job_id)
        except asyncio.CancelledError:
            job.status = "cancelled"
            job.stage = "已取消"
            for item in job.items:
                if item["status"] in {"queued", "running"}:
                    item["status"] = "cancelled"
            self._persist(job)
        except LLMBudgetExceeded:
            job.status = "error"
            job.error = "LLM 日配额已用尽；可稍后重试或改用离线模式"
            self._persist(job)
        except Exception:  # noqa: BLE001
            job.status = "error"
            job.error = "审校失败，请稍后重试"
            self._persist(job)
        finally:
            job.task = None

    def cancel(self, job: Job) -> None:
        job.cancel_event.set()
        if job.task is not None:
            job.task.cancel()

    def _prune(self) -> None:
        cutoff = time.time() - self.ttl
        for key, job in list(self._jobs.items()):
            if job.created < cutoff and job.status in {"done", "partial", "error", "cancelled"}:
                self._jobs.pop(key, None)
                self._meta.delete(key)


job_store = JobStore()
