"""审校流水线：解析 → 规则引擎 → 检索接地 LLM 逐段审校 → 复审 Agent → 融合 → 报告。

离线模式（无 Key / PUBLIC_DEPLOY=1）：跳过 LLM 与复审 Agent，
仅规则引擎生效，其余流程完全一致（演示可用、测试可跑）。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from datetime import datetime

from api.agent.verify import VerifyAgent
from api.cache import report_cache
from api.config import get_settings
from api.fusion import fuse
from api.llm.client import LLMBudgetExceeded, LLMClient
from api.llm.reviewer import ParagraphReviewer
from api.parsers import parse_document
from api.report import build_report
from api.retrieval.tfidf import CorpusRetriever
from api.rules.engine import RuleEngine
from api.schemas import Finding, Paragraph, Report


async def _verify_safely(
    agent: VerifyAgent, candidates: list[Finding]
) -> tuple[list[Finding], list[dict], bool]:
    """复审失败降级：预算耗尽时保留候选，不把整篇审校打成 500。"""
    try:
        verified, trajectory = await agent.verify(candidates)
        return verified, trajectory, False
    except LLMBudgetExceeded:
        return list(candidates), [], True


def _report_mode(base_mode: str, llm_calls: int, failed_paragraphs: int, budget_hit: bool) -> str:
    """LLM 模式降级标记：预算耗尽或全部段落调用失败时，明确标 degraded。"""
    if base_mode == "llm" and (budget_hit or (llm_calls == 0 and failed_paragraphs > 0)):
        return "degraded"
    return base_mode


class ReviewPipeline:
    def __init__(self) -> None:
        s = get_settings()
        self.retriever = CorpusRetriever()
        self.settings = s
        self._llm: LLMClient | None = None

    @property
    def llm(self) -> LLMClient | None:
        if self.settings.llm_enabled and self._llm is None:
            self._llm = LLMClient()
        return self._llm if self.settings.llm_enabled else None

    def llm_mode(self) -> str:
        return "llm" if self.settings.llm_enabled else "offline"

    async def analyze(
        self,
        filename: str,
        raw: bytes,
        progress: Callable[[int, str], None] | None = None,
        use_cache: bool = True,
    ) -> Report:
        start = time.perf_counter()

        def tick(pct: int, stage: str) -> None:
            if progress is not None:
                progress(max(0, min(100, pct)), stage)

        tick(3, "解析文档")
        s = get_settings()
        cache_key = report_cache.key(filename, raw)
        cached = report_cache.get(cache_key) if use_cache else None
        if cached is not None:
            cached.report_id = uuid.uuid4().hex[:12]
            cached.created_at = datetime.now().isoformat(timespec="seconds")
            cached.cached = True
            cached.stats = cached.stats.model_copy(update={"elapsed_ms": 0, "llm_calls": 0})
            tick(100, "缓存命中")
            return cached
        # 解析与规则匹配是 CPU 工作，放线程池，避免阻塞事件循环
        all_paragraphs = await asyncio.to_thread(parse_document, filename, raw)
        tick(12, "解析完成")
        input_paragraphs = len(all_paragraphs)
        input_chars = sum(len(p.text) for p in all_paragraphs)

        # 单段超长截断 + 段数截断全部显式记录，不再静默
        truncated_chars = 0
        for p in all_paragraphs:
            if len(p.text) > s.max_para_chars:
                truncated_chars += len(p.text) - s.max_para_chars
                p.text = p.text[: s.max_para_chars]
        # 段数上限 + 总字符预算双重截断：真实长稿按预算送审，截断量显式上报
        kept: list[Paragraph] = []
        review_budget = 0
        for p in all_paragraphs[: s.max_paragraphs]:
            if s.max_review_chars > 0 and kept and review_budget + len(p.text) > s.max_review_chars:
                break
            kept.append(p)
            review_budget += len(p.text)
        truncated_paragraphs = max(0, len(all_paragraphs) - len(kept))
        reviewed_chars = sum(len(p.text) for p in kept)
        coverage = round(reviewed_chars / input_chars, 4) if input_chars else 1.0
        paragraphs = kept
        title = next((p.text for p in paragraphs if p.is_title), "")

        # 规则引擎按请求创建：避免 suppressed_spans 在多请求间互相覆盖
        rules = RuleEngine()
        tick(18, "规则引擎")
        rule_findings, guard_suppressed = await asyncio.to_thread(rules.check, paragraphs)
        tick(25, "规则引擎完成")

        llm_calls = 0
        trajectory: list[dict] = []
        review = None
        budget_hit = False
        if self.llm is not None:
            with self.llm.request_scope() as call_counter:
                reviewer = ParagraphReviewer(self.llm, self.retriever)
                review = await reviewer.review(
                    paragraphs,
                    title,
                    on_progress=lambda done, total: tick(
                        25 + int(55 * done / max(1, total)), f"LLM 审校 {done}/{total} 段"
                    ),
                )
                # 稿件级跨段一致性核查（单次调用）
                from api.llm.consistency import ConsistencyChecker

                tick(82, "一致性核查")
                consistency_findings = await ConsistencyChecker(self.llm).check(paragraphs, title)
                tick(86, "一致性核查完成")
                llm_all = review.findings + consistency_findings
                # 护栏豁免联动：本请求自己的 guarded spans（不再读共享属性）
                suppressed = rules.suppressed_spans

                def _in_suppressed(f: Finding) -> bool:
                    return any(
                        sp == f.para_idx and max(0, min(f.end, se) - max(f.start, ss)) > 0
                        for sp, ss, se in suppressed
                    )

                llm_all = [f for f in llm_all if not _in_suppressed(f)]
                merged = fuse(rule_findings, llm_all)
                # 复审 Agent：核验 A 级 + LLM 来源的 B 级
                candidates = [
                    f
                    for f in merged
                    if f.severity == "A" or (f.severity == "B" and f.source == "llm")
                ][: s.verify_agent_max_items]
                agent = VerifyAgent(self.llm, self.retriever, rules)
                tick(90, "复审 Agent")
                verified, trajectory, budget_hit = await _verify_safely(agent, candidates)
                tick(95, "复审完成")
                llm_calls = call_counter[0]
                final = apply_verdicts(merged, candidates, verified)
        else:
            final = list(rule_findings)
            final.sort(key=lambda f: (f.para_idx, f.start))
            for i, f in enumerate(final):
                f.finding_id = f"F{i + 1:03d}"

        elapsed = int((time.perf_counter() - start) * 1000)
        from api.revise import is_auto_fixable

        auto_fixable = sum(1 for f in final if is_auto_fixable(f))
        # 依据可验证率：有出处引文且能定位到词库/语料条目的差错占比
        basis_verified = sum(
            1 for f in final if f.basis_quote and (f.basis or f.rule_id)
        )
        basis_coverage = round(basis_verified / len(final), 4) if final else 1.0
        mode = _report_mode(
            self.llm_mode(),
            llm_calls,
            review.raw_failed if review is not None else 0,
            budget_hit,
        )
        tick(98, "生成报告")
        report = build_report(
            report_id=uuid.uuid4().hex[:12],
            filename=filename,
            file_type=filename.rsplit(".", 1)[-1].lower() if "." in filename else "txt",
            paragraphs=paragraphs,
            findings=final,
            llm_mode=mode,
            llm_calls=llm_calls,
            elapsed_ms=elapsed,
            guard_suppressed=guard_suppressed,
            agent_trajectory=trajectory,
            auto_fixable=auto_fixable,
            basis_coverage=basis_coverage,
            llm_failed_paragraphs=review.raw_failed if review is not None else 0,
            input_paragraphs=input_paragraphs,
            reviewed_paragraphs=len(paragraphs),
            input_chars=input_chars,
            reviewed_chars=reviewed_chars,
            truncated_paragraphs=truncated_paragraphs,
            truncated_chars=truncated_chars,
            truncated=bool(truncated_paragraphs or truncated_chars),
            coverage=coverage,
        )
        if use_cache:
            report_cache.put(cache_key, report)
        tick(100, "完成")
        return report


def apply_verdicts(
    merged: list[Finding],
    candidates: list[Finding],
    verified: list[Finding],
) -> list[Finding]:
    """把复审 Agent 的裁决（verified 中被 drop 的候选）应用回 merged 列表。

    verified 是 candidates 经过核验后的存活子集（对象同引用），
    drop 即从 candidates 移除 → merged 中对应对象也要移除。
    """
    kept_ids = {id(f) for f in verified}
    dropped = [f for f in candidates if id(f) not in kept_ids]
    result = [f for f in merged if not any(f is d for d in dropped)]
    result.sort(key=lambda f: (f.para_idx, 1 if (f.start == 0 and f.end <= 1) else 0, f.start, f.end))
    for i, f in enumerate(result):
        f.finding_id = f"F{i + 1:03d}"
    return result
