"""复审 Agent：对重大/存疑发现发起工具调用二次核验。

这是作品"智能体"属性的核心体现：模型可在受限轮次内自主调用
corpus_search / lexicon_lookup 两个工具查证，再输出最终裁决
（确认 keep / 降级 downgrade / 驳回 drop）。全部工具调用轨迹
随报告留档，可审计。
"""

from __future__ import annotations

import json

from api.config import get_settings
from api.llm.client import LLMClient, extract_json
from api.retrieval.tfidf import CorpusRetriever, load_corpus
from api.rules.engine import RuleEngine
from api.schemas import Finding

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "corpus_search",
            "description": "在审校依据语料库中检索规范条目（输入自然语言查询）",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索词，如'涉台表述规范'"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lexicon_lookup",
            "description": "查询词库中是否存在某词条及其规范建议（精确匹配）",
            "parameters": {
                "type": "object",
                "properties": {
                    "term": {"type": "string", "description": "待查词条原文"},
                },
                "required": ["term"],
            },
        },
    },
]

VERIFY_SYSTEM = """你是复审编辑（清源审校·复审Agent）。初审引擎给出了一批待核验的审校发现。
你的职责：逐条核验后给出最终裁决，宁可漏报不可误报。

核验手段（按需调用）：
- corpus_search(query)：检索规范语料库，验证发现的依据是否真实存在；
- lexicon_lookup(term)：精确查询词库，验证词条与建议是否成立。

裁决规则：
- 依据确凿、表述恰当 → keep（可附 basis_id 补充依据）；
- 依据不足或把握不足 → downgrade（降为 C 级提示）；
- 明显错误、误报、或 span 与问题不符 → drop。

最终只输出一个 JSON（无工具调用时直接输出）：
{"verdicts":[{"index":0,"action":"keep|downgrade|drop","severity":"A|B|C","reason":"一句话理由","basis_id":"语料id或null"}]}
verdicts 必须覆盖全部待核发现的 index。"""


class VerifyAgent:
    def __init__(self, llm: LLMClient, retriever: CorpusRetriever, rules: RuleEngine) -> None:
        self.llm = llm
        self.retriever = retriever
        self.rules = rules
        # 依据 id 是主键，不能用“id 当自然语言查询”去检索（43 个 id 实测 0 命中）
        self._corpus_by_id = {e.id: e for e in load_corpus()}
        s = get_settings()
        self.max_tool_calls = s.verify_agent_max_tools

    def basis_entry(self, basis_id: str):
        """按主键取语料条目（不再把 id 当自然语言查询）。"""
        return self._corpus_by_id.get(str(basis_id))

    def _run_tool(self, name: str, args: dict) -> str:
        if name == "corpus_search":
            results = self.retriever.search(args.get("query", ""), top_k=3)
            payload = [
                {"id": r.entry.id, "title": r.entry.title, "text": r.entry.text, "source": r.entry.source}
                for r in results
            ]
            return json.dumps({"results": payload}, ensure_ascii=False)
        if name == "lexicon_lookup":
            term = args.get("term", "").strip()
            hits = [
                {
                    "id": e.id,
                    "category": e.category,
                    "severity": e.severity,
                    "suggestion": e.suggestion,
                    "source": e.source,
                }
                for e in self.rules.entries
                if e.type == "literal" and e.pattern == term
            ]
            return json.dumps({"matches": hits}, ensure_ascii=False)
        return json.dumps({"error": f"未知工具 {name}"}, ensure_ascii=False)

    async def verify(self, candidates: list[Finding]) -> tuple[list[Finding], list[dict]]:
        """对候选发现核验。返回（更新后的发现列表, 工具轨迹）。"""
        if not candidates:
            return [], []
        items = [
            {
                "index": i,
                "para_idx": f.para_idx,
                "span": f.text,
                "category": f.category,
                "severity": f.severity,
                "suggestion": f.suggestion,
                "current_basis": f.basis,
            }
            for i, f in enumerate(candidates)
        ]
        messages: list[dict] = [
            {"role": "system", "content": VERIFY_SYSTEM},
            {
                "role": "user",
                "content": (
                    "待核验发现列表：\n"
                    f"{json.dumps(items, ensure_ascii=False, indent=1)}\n\n"
                    "请逐条核验（可调用工具），然后输出最终裁决 JSON。"
                ),
            },
        ]

        trajectory: list[dict] = []
        verdicts: list[dict] | None = None
        for _ in range(self.max_tool_calls):
            msg = await self.llm.chat(messages, tools=TOOLS_SCHEMA)
            tool_calls = getattr(msg, "tool_calls", None)
            if tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": msg.content or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.function.name,
                                    "arguments": tc.function.arguments,
                                },
                            }
                            for tc in tool_calls
                        ],
                    }
                )
                for tc in tool_calls:
                    try:
                        args = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = self._run_tool(tc.function.name, args)
                    trajectory.append({"tool": tc.function.name, "args": args})
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": result,
                        }
                    )
                continue
            # 无工具调用 → 尝试解析最终裁决
            try:
                data = extract_json(msg.content or "")
                verdicts = data.get("verdicts", [])
            except Exception:  # noqa: BLE001
                verdicts = None
            break

        # 应用裁决
        updated: list[Finding] = []
        if verdicts is None:
            return list(candidates), trajectory
        by_idx = {v.get("index"): v for v in verdicts if isinstance(v, dict)}
        for i, finding in enumerate(candidates):
            v = by_idx.get(i, {})
            action = str(v.get("action", "keep")).lower()
            if action == "drop":
                continue
            if action == "downgrade":
                finding.severity = "C"
                finding.basis = finding.basis or None
            elif action == "keep":
                basis_id = v.get("basis_id")
                if basis_id and basis_id != finding.basis:
                    entry = self.basis_entry(basis_id)
                    if entry is not None:
                        finding.basis = entry.id
                        finding.basis_kind = "corpus"
                        finding.basis_quote = f"{entry.source}｜{entry.text}"
                new_sev = str(v.get("severity", finding.severity)).upper()
                if new_sev in {"A", "B", "C"}:
                    # 接地护栏（与初审口径一致）：LLM 来源发现升级为 A/B 必须有
                    # 已校验的语料依据；规则来源发现的依据由词库 source 标签承载。
                    # 升级点显式自查，不依赖候选筛选的前置保证。
                    if new_sev in {"A", "B"} and finding.source == "llm" and not finding.basis:
                        new_sev = "C"
                    finding.severity = new_sev
            updated.append(finding)
        return updated, trajectory
