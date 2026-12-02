"""依据证据链：把每条差错的规范出处落成可查询记录。

设计目标（对齐评审建议「规则条目 → 出处 → 可点击链接」）：
- 词库条目、语料条目、内置格式规则都能按 id 取回完整依据；
- 前端差错卡可点击「核对依据」拉取本条记录，编辑无需翻规范手册；
- 只返回本作品自有的整理稿内容，不伪造外部链接。
"""

from __future__ import annotations

import re
from typing import Any

from api.retrieval.tfidf import load_corpus
from api.rules.engine import load_lexicon

_ID_RE = re.compile(r"^[A-Za-z0-9\-]{1,32}$")

# 格式规则（规则引擎内置，非词库条目）的依据元数据。
# 与 api/rules/engine.py 中 FMT-00x / NUM-05 的 source 文案保持一致；
# tests/test_evidence.py 会校验引擎输出的规则 id 都能在此查到。
FORMAT_RULES: dict[str, dict[str, str]] = {
    "FMT-001": {
        "title": "重复标点",
        "category": "标点与格式",
        "severity": "B",
        "text": "标点重复使用，应只保留一个。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-002": {
        "title": "中文语境英文省略号",
        "category": "标点与格式",
        "severity": "B",
        "text": "中文省略号规范形式为“……”（六个小圆点）。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-003": {
        "title": "中文后英文句号",
        "category": "标点与格式",
        "severity": "B",
        "text": "中文语境应使用中文句号“。”。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-004": {
        "title": "中文后英文逗号",
        "category": "标点与格式",
        "severity": "B",
        "text": "中文语境应使用中文逗号“，”。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-005": {
        "title": "括号配对",
        "category": "标点与格式",
        "severity": "C",
        "text": "本段括号疑不配对，请检查“（）”是否成对。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-006": {
        "title": "书名号配对",
        "category": "标点与格式",
        "severity": "C",
        "text": "本段书名号疑不配对，请检查“《》”是否成对。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-007": {
        "title": "引号配对",
        "category": "标点与格式",
        "severity": "C",
        "text": "本段引号疑不配对，请检查““””是否成对（跨段引用请忽略）。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-008": {
        "title": "相邻数字概数加顿号",
        "category": "标点与格式",
        "severity": "C",
        "text": "相邻数字连用表概数时中间不加顿号（如“三四天”）；若为并列列举请确认无误。",
        "source": "GB/T 15834—2011《标点符号用法》（要点整理）",
    },
    "FMT-009": {
        "title": "全角数字",
        "category": "数字与计量",
        "severity": "B",
        "text": "应使用半角阿拉伯数字，避免全角数字。",
        "source": "GB/T 15835—2011《出版物上数字用法》（要点整理）",
    },
    "NUM-05": {
        "title": "倍数误用于减少",
        "category": "数字与计量",
        "severity": "B",
        "text": "倍数一般仅用于增加；表示减少应改用分数或百分比（如“降低30%”）。",
        "source": "GB/T 15835—2011《出版物上数字用法》（要点整理）",
    },
}


def get_evidence(kind: str, evidence_id: str) -> dict[str, Any] | None:
    """按（类型, id）取依据记录；非法 id 或不存在返回 None。"""
    if not _ID_RE.fullmatch(evidence_id or ""):
        return None
    if kind == "rule":
        for entry in load_lexicon()[0]:
            if entry.id == evidence_id:
                return {
                    "kind": "rule",
                    "id": entry.id,
                    "title": entry.pattern,
                    "category": entry.category,
                    "severity": entry.severity,
                    "text": entry.suggestion,
                    "source": entry.source,
                    "tags": [],
                }
        # 兼容旧调用：格式规则也可经 kind=rule 查询
        meta = FORMAT_RULES.get(evidence_id)
        if meta:
            return {"kind": "format", "id": evidence_id, **meta, "tags": []}
        return None
    if kind == "format":
        meta = FORMAT_RULES.get(evidence_id)
        if meta:
            return {"kind": "format", "id": evidence_id, **meta, "tags": []}
        return None
    if kind == "corpus":
        for entry in load_corpus():
            if entry.id == evidence_id:
                return {
                    "kind": "corpus",
                    "id": entry.id,
                    "title": entry.title,
                    "category": "规范语料",
                    "severity": "",
                    "text": entry.text,
                    "source": entry.source,
                    "tags": list(entry.tags),
                }
        return None
    return None


def rule_evidence_ids() -> set[str]:
    """全部可查询的规则依据 id（词库 + 内置格式规则），供测试校验。"""
    return {e.id for e in load_lexicon()[0]} | set(FORMAT_RULES)
