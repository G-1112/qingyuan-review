"""构建 dev/holdout 分层盲测集。

- 校验每条 label 的 span 必须真实存在于对应段落；
- 按 group 分层、组内洗牌（seed=2026）后 50/50 划分；
- 输出 data/evalset/{split.json, dev.jsonl, holdout.jsonl}。

用法：python scripts/build_evalset.py
"""

from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = ROOT / "data" / "evalset"


def main() -> None:
    src = EVAL_DIR / "manuscripts.json"
    data = json.loads(src.read_text(encoding="utf-8"))
    seed = int(data.get("seed", 2026))
    manuscripts = data["manuscripts"]

    # 1) 校验 span 存在性
    problems = []
    for m in manuscripts:
        for lb in m["labels"]:
            para = m["paragraphs"][lb["para_idx"]]
            if lb["span"] not in para:
                problems.append(f"{m['id']} label span 不存在: {lb['span']}")
            if lb.get("kind") == "error" and lb["span"] not in para:
                problems.append(f"{m['id']} error span 缺失: {lb['span']}")
    if problems:
        for p in problems:
            print("✗", p)
        raise SystemExit(1)
    print(f"✓ span 校验通过（{len(manuscripts)} 篇稿件，"
          f"{sum(len(m['labels']) for m in manuscripts)} 条标注）")

    # 2) 分层划分
    rng = random.Random(seed)
    by_group: dict[str, list] = defaultdict(list)
    for m in manuscripts:
        by_group[m["group"]].append(m)
    dev, holdout = [], []
    for group in sorted(by_group):
        items = by_group[group][:]
        rng.shuffle(items)
        half = len(items) // 2
        dev.extend(items[:half])
        holdout.extend(items[half:])
        # 奇数组：最后一篇归 dev（保证开发集略大）
        if len(items) % 2 == 1:
            moved = holdout.pop()
            dev.append(moved)
    # dev 不应过小
    if len(dev) < len(holdout):
        dev, holdout = holdout, dev

    split = {
        "seed": seed,
        "dev": sorted(m["id"] for m in dev),
        "holdout": sorted(m["id"] for m in holdout),
    }
    (EVAL_DIR / "split.json").write_text(
        json.dumps(split, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    for name, items in (("dev", dev), ("holdout", holdout)):
        with (EVAL_DIR / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for m in sorted(items, key=lambda x: x["id"]):
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
    n_err = sum(1 for m in manuscripts if any(lb.get("kind") == "error" for m2 in [m] for lb in m["labels"]))
    print(f"✓ dev {len(dev)} 篇 / holdout {len(holdout)} 篇（含干净稿与陷阱稿）")
    print("  dev :", " ".join(split["dev"]))
    print("  hold:", " ".join(split["holdout"]))


if __name__ == "__main__":
    main()
