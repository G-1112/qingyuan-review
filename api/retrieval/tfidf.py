"""纯 Python 字符 bigram TF-IDF 语料检索器（零第三方依赖）。

选型依据：团队在通用赛道对照实验（R-RAG-01）中实测，BM25 相对 TF-IDF 的
盲评优势未能带来端到端收益，最终回退 TF-IDF。本作品沿用该已验证选型：
实现简单、效果可复现、无外部服务依赖。
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from api.config import CORPUS_DIR
from api.schemas import CorpusEntry, CorpusSearchResult


def _char_bigrams(text: str) -> Counter[str]:
    """中文字符 bigram + 英数 token 混合切分。"""
    text = text.lower()
    tokens: Counter[str] = Counter()
    cn = re.sub(r"[^\u4e00-\u9fff]", " ", text)
    for seg in cn.split():
        if len(seg) == 1:
            tokens[seg] += 1
        else:
            for i in range(len(seg) - 1):
                tokens[seg[i : i + 2]] += 1
    for tok in re.findall(r"[a-z0-9]+", text):
        tokens[tok] += 1
    return tokens


@lru_cache(maxsize=2)
def load_corpus(path_str: str | None = None) -> tuple[CorpusEntry, ...]:
    path = Path(path_str) if path_str else CORPUS_DIR / "norm_entries.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return tuple(
        CorpusEntry(
            id=raw["id"],
            title=raw["title"],
            text=raw["text"],
            source=raw["source"],
            tags=raw.get("tags", []),
        )
        for raw in data.get("entries", [])
    )


class CorpusRetriever:
    """TF-IDF 余弦相似度检索。"""

    def __init__(self, corpus_path: str | None = None) -> None:
        self.entries = load_corpus(corpus_path)
        self._doc_vectors: list[dict[str, float]] = []
        self._doc_norms: list[float] = []
        self._idf: dict[str, float] = {}
        self._build_index()

    def _build_index(self) -> None:
        n = len(self.entries)
        if n == 0:
            return
        dfs: Counter[str] = Counter()
        doc_counts: list[Counter[str]] = []
        for entry in self.entries:
            tokens = _char_bigrams(entry.title + " " + entry.text + " " + " ".join(entry.tags))
            doc_counts.append(tokens)
            for tok in tokens:
                dfs[tok] += 1
        self._idf = {
            tok: math.log((n + 1) / (df + 1)) + 1.0 for tok, df in dfs.items()
        }
        for tokens in doc_counts:
            total = sum(tokens.values()) or 1
            vec = {
                tok: (cnt / total) * self._idf.get(tok, 1.0)
                for tok, cnt in tokens.items()
            }
            self._doc_vectors.append(vec)
            # 预计算文档向量模长：检索时不再对每个文档重复开方
            self._doc_norms.append(math.sqrt(sum(w * w for w in vec.values())) or 0.0)

    @staticmethod
    def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
        if len(a) > len(b):
            a, b = b, a
        dot = sum(w * b.get(tok, 0.0) for tok, w in a.items())
        na = math.sqrt(sum(w * w for w in a.values()))
        nb = math.sqrt(sum(w * w for w in b.values()))
        if na == 0 or nb == 0:
            return 0.0
        return dot / (na * nb)

    @staticmethod
    def _cosine_pre(
        a: dict[str, float], na: float, b: dict[str, float], nb: float
    ) -> float:
        """使用预计算模长的余弦相似度（查询向量只算一次模长）。"""
        if na == 0.0 or nb == 0.0:
            return 0.0
        dot = sum(w * b.get(tok, 0.0) for tok, w in a.items())
        return dot / (na * nb)

    def search(self, query: str, top_k: int = 3) -> list[CorpusSearchResult]:
        if not self.entries or not query.strip():
            return []
        tokens = _char_bigrams(query)
        total = sum(tokens.values()) or 1
        qvec = {
            tok: (cnt / total) * self._idf.get(tok, 1.0) for tok, cnt in tokens.items()
        }
        qnorm = math.sqrt(sum(w * w for w in qvec.values()))
        scored = [
            (self._cosine_pre(qvec, qnorm, dv, norm), i)
            for i, (dv, norm) in enumerate(zip(self._doc_vectors, self._doc_norms))
        ]
        scored.sort(key=lambda x: -x[0])
        results = []
        for score, idx in scored[:top_k]:
            if score <= 0:
                continue
            results.append(CorpusSearchResult(entry=self.entries[idx], score=round(score, 4)))
        return results

    def search_text(self, query: str, top_k: int = 3) -> list[CorpusEntry]:
        return [r.entry for r in self.search(query, top_k=top_k)]
