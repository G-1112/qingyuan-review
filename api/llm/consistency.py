"""跨段一致性核查：稿件级事实矛盾检出。

只检"同一事实在不同段落表述矛盾"（数量/时间/名称/时序），
严格防误报：概念缩写、概数并存、合理的分期推进不算矛盾；
拿不准一律不报；依据固定接地 FC-04（无依据发现直接丢弃）。
"""

from __future__ import annotations

import asyncio
import re

from api.config import get_settings
from api.llm.client import LLMClient
from api.retrieval.tfidf import load_corpus
from api.schemas import Finding, Paragraph

CONSISTENCY_SYSTEM = """你是稿件事实核查编辑（清源审校·一致性核查）。输入整篇稿件（分段编号，如【P1】…）。
任务：仅检出"同一事实在不同段落表述矛盾"的一致性差错，例如：
- 同一数量前后不一致（前文"八个试点社区"，后文"九个试点社区"）；
- 同一日期/时间前后矛盾（前文"12月30日"，后文"12月31日"）；
- 同一专有名称前后不一致（前文"惠邻社区食堂"，后文"惠邻养老食堂"指同一食堂）；
- 动作时序矛盾（前文"已竣工"，后文同一工程"正在施工"）。

【严格防误报，拿不准一律不报】
- 概数与精确数并存（"超过三千人"与"三千零五十人"）不算矛盾；
- 全称与简称、别名不算矛盾；
- 合理的分期分批推进（"一期…二期…"、"先…随后…"）不算矛盾；
- 不同对象数值不同不算矛盾。

【依据规则】你只能引用上下文 <corpus> 中的语料条目 id（basis_id 填 FC-04）。
没有把握或无法给出依据的发现不要输出。

【输出】只输出 JSON（无其它文字）：
{"findings":[{"para_idx":矛盾所在段落的序号（从0开始计数：【P1】为0、【P2】为1，以此类推）,"span":"该段中的连续原文片段","severity":"B","suggestion":"指出与哪一段的什么表述矛盾，并给出统一表述","basis_id":"FC-04","reason":"一句话说明矛盾"}]}
没有发现输出 {"findings":[]}。"""


# 边界段是否含"可跨段矛盾的事实锚点"。只有含数字/日期/数量等锚点的边界段
# 才需要在相邻窗口重复送审；纯叙述段重叠只是白白多烧一次词元。
_FACT_MARKER_RE = re.compile(
    r"\d|[零一二三四五六七八九十百千万亿两]|年|月|日|时|点|元|人|个|座|处|"
    r"公里|米|%|％|第[零一二三四五六七八九十]"
)


class ConsistencyChecker:
    """稿件级一致性核查（按字符预算滑窗分次调用，覆盖全文）。

    长稿不再整篇硬截断：按 max_total_chars 切成若干窗口；仅当窗口边界段含
    数字/日期/数量等事实锚点时才重叠 1 段，避免长稿调用数近线性翻倍。
    各窗口并发核查后按 (para_idx, start, end) 去重。
    """

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm
        s = get_settings()
        self.max_total_chars = s.max_total_chars

    @staticmethod
    def _block(p: Paragraph) -> str:
        return f"【P{p.para_idx + 1}】{p.text}"

    @staticmethod
    def _has_fact_marker(p: Paragraph) -> bool:
        return bool(_FACT_MARKER_RE.search(p.text))

    def _windows(self, paragraphs: list[Paragraph]) -> list[list[Paragraph]]:
        """按字符预算切窗；只有含事实锚点的边界段才在相邻窗口重复送审。"""
        windows: list[list[Paragraph]] = []
        cur: list[Paragraph] = []
        cur_len = 0
        for p in paragraphs:
            block_len = len(self._block(p)) + 1
            if cur and cur_len + block_len > self.max_total_chars:
                windows.append(cur)
                overlap = cur[-1] if self._has_fact_marker(cur[-1]) else None
                cur = [overlap] if overlap is not None else []
                cur_len = len(self._block(overlap)) + 1 if overlap is not None else 0
            cur.append(p)
            cur_len += block_len
        if cur:
            windows.append(cur)
        return windows

    async def check(self, paragraphs: list[Paragraph], title: str) -> list[Finding]:
        evidence = [e for e in load_corpus() if e.id == "FC-04"]
        if not evidence:
            return []
        windows = self._windows(paragraphs)
        results = await asyncio.gather(
            *(self._check_window(w, title, evidence) for w in windows)
        )
        findings: list[Finding] = []
        seen: set[tuple[int, int, int]] = set()
        for window_findings in results:
            for f in window_findings:
                key = (f.para_idx, f.start, f.end)
                if key in seen:
                    continue
                seen.add(key)
                findings.append(f)
        findings.sort(key=lambda f: (f.para_idx, f.start, f.end))
        return findings

    async def _check_window(
        self, paragraphs: list[Paragraph], title: str, evidence: list
    ) -> list[Finding]:
        corpus_block = "\n".join(f"- id={e.id} | {e.title} | {e.text}" for e in evidence)
        manuscript = "\n".join(self._block(p) for p in paragraphs)
        user_msg = (
            f"稿件标题：{title or '（无标题）'}\n\n"
            f"<corpus>\n{corpus_block}\n</corpus>\n\n"
            f"<manuscript>\n{manuscript}\n</manuscript>\n\n"
            "请按系统规则核查全文一致性并输出 JSON。span 必须是所给段落内的逐字连续片段。"
        )
        messages = [
            {"role": "system", "content": CONSISTENCY_SYSTEM},
            {"role": "user", "content": user_msg},
        ]
        try:
            data = await self.llm.chat_json(messages)
        except Exception:  # noqa: BLE001 — 单窗口失败不拖垮整篇
            return []

        findings: list[Finding] = []
        for item in data.get("findings", []) or []:
            if not isinstance(item, dict):
                continue
            try:
                para_idx = int(item.get("para_idx", -1))
            except (TypeError, ValueError):
                continue
            span = str(item.get("span", "")).strip()
            if not span:
                continue
            # 双重校验容错：模型可能按【P#】标签输出 1 基序号，
            # span 在哪个候选段落里真实存在，就以哪个为准。
            # 注意必须按 Paragraph.para_idx 全局序号查找：滑窗下窗口内位置 ≠ 全局序号。
            by_idx = {p.para_idx: p for p in paragraphs}
            para = None
            start = -1
            for cand in (para_idx, para_idx - 1):
                candidate = by_idx.get(cand)
                if candidate is not None and span in candidate.text:
                    para = candidate
                    start = para.text.find(span)
                    break
            if para is None or start == -1:
                continue
            basis_id = item.get("basis_id")
            if basis_id != "FC-04":
                # 无接地依据的矛盾判断 → 不输出（宁漏勿误）
                continue
            entry = evidence[0]
            findings.append(
                Finding(
                    para_idx=para.para_idx,
                    start=start,
                    end=start + len(span),
                    text=span,
                    category="一致性问题",
                    severity="B",
                    suggestion=str(item.get("suggestion", "")).strip(),
                    basis=basis_id,
                    basis_kind="corpus",
                    basis_quote=f"{entry.source}｜{entry.text}",
                    source="llm",
                )
            )
        return findings
