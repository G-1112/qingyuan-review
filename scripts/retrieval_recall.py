"""检索命中率评测（F8）：规范依据检索是接地链路第一环。

口径：
- 查询方式与线上一致（reviewer.py）：query = 标注所在段落前 300 字，top_k=3；
- 应命中条目按标注类别映射到语料族（易错词类主要依据域在词库，单独列示）；
- 命中 = top-3 结果中包含该族的任一条目；
- 评测对象 = 评测集全部标注（kind ∈ error/semantic/consistency）。

用法：python scripts/retrieval_recall.py --dump docs/_retrieval_eval.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FAMILY = {
    "标点与格式": {"GB-01", "GB-02", "GB-03", "GB-04", "GB-05", "GB-06", "GB-07", "GB-08"},
    "数字与计量": {"NUM-01", "NUM-02", "NUM-03", "NUM-04", "NUM-05", "NUM-06"},
    "禁用词与规范用语": {"XH-01", "XH-02", "XH-03", "XH-04", "XH-05", "XH-06", "XH-07", "XH-08"},
    "称谓与专名": {"XH-01", "XH-02", "XH-03", "XH-04", "XH-05", "XH-06", "XH-07", "XH-08",
                "ORG-01", "ORG-02", "ORG-03", "ORG-04"},
    "语法搭配": {"GR-01", "GR-02", "GR-03", "GR-04", "GR-05", "GR-06"},
    "一致性问题": {"FC-04"},
    "易错词": {"CI-01", "CI-02", "CI-03", "CI-04", "CI-05", "CI-06"},
}

QUERY_HEAD = 300  # 与 reviewer.py 线上行为一致
TOP_K = 3


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", default="")
    args = ap.parse_args()

    from api.retrieval.tfidf import CorpusRetriever

    data = json.loads((ROOT / "data" / "evalset" / "manuscripts.json").read_text(encoding="utf-8"))
    retriever = CorpusRetriever()

    stats: dict[str, dict[str, int]] = defaultdict(lambda: {"n": 0, "hit": 0})
    misses = []
    for m in data["manuscripts"]:
        for lb in m["labels"]:
            if lb.get("kind") not in {"error", "semantic", "consistency"}:
                continue
            fam = FAMILY.get(lb["category"])
            if not fam:
                continue
            para_text = m["paragraphs"][lb["para_idx"]]
            hits = retriever.search_text(para_text[:QUERY_HEAD], top_k=TOP_K)
            ids = [e.id for e in hits]
            ok = any(i in fam for i in ids)
            s = stats[lb["category"]]
            s["n"] += 1
            s["hit"] += int(ok)
            if not ok:
                misses.append({"id": m["id"], "cat": lb["category"], "span": lb["span"][:20], "top3": ids})

    total_n = sum(s["n"] for s in stats.values())
    total_hit = sum(s["hit"] for s in stats.values())
    print(f"检索命中率 recall@{TOP_K}（查询=段落前{QUERY_HEAD}字，与线上一致）")
    for cat, s in sorted(stats.items(), key=lambda kv: -kv[1]["n"]):
        print(f"  {cat:12s} {s['hit']}/{s['n']} = {s['hit']/s['n']:.3f}")
    print(f"  合计         {total_hit}/{total_n} = {total_hit/total_n:.3f}")
    if misses:
        print("未命中样例:")
        for x in misses[:10]:
            print(f"  {x['id']} [{x['cat']}] {x['span']} top3={x['top3']}")

    if args.dump:
        out = ROOT / args.dump
        out.write_text(
            json.dumps(
                {
                    "config": {"query_head": QUERY_HEAD, "top_k": TOP_K},
                    "by_category": {k: v for k, v in stats.items()},
                    "total": {"n": total_n, "hit": total_hit, "recall": round(total_hit / total_n, 4)},
                    "misses": misses,
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
        print(f"\n✓ 已保存 {out}")


if __name__ == "__main__":
    main()
