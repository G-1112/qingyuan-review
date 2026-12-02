"""双标注者一致性（Krippendorff α）计算与待标注模板导出。

用法：
  # 1) 从已有标注集导出"待第二标注者填写"的模板（不含标签，避免锚定效应）
  python scripts/inter_annotator_agreement.py --a data/evalset/holdout.jsonl --export second_annotations.jsonl

  # 2) 第二标注者填好 labels 后计算一致性
  python scripts/inter_annotator_agreement.py --a data/evalset/holdout.jsonl --b second_annotations.jsonl --out docs/_iaa.json

口径：单位=稿件，取值=该稿件是否含某类别差错（0/1）。这是"类别级检出一致性"，
不是 span 级逐字一致性；span 级另给精确匹配率与重叠匹配率，两套口径一起报，避免
单靠一个 α 掩盖定位分歧。

注意：本脚本不生成、不模拟第二标注者。没有真实第二份标注时，α 必须用 --export
产出模板后由人填，任何"自动生成对照标注"的做法都不算 IAA。
"""

from __future__ import annotations

import argparse
import json
from difflib import SequenceMatcher
from pathlib import Path


def load_labels(path: str | Path) -> dict[str, dict]:
    """支持 jsonl（dev/holdout/tuning）与 json（manuscripts 列表）两种格式。

    返回 {id: {"labels": [...], "paragraphs": [...]}}，paragraphs 供 span 归一定位。
    """
    p = Path(path)
    if p.suffix == ".jsonl":
        rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        data = json.loads(p.read_text(encoding="utf-8"))
        rows = data.get("manuscripts", []) if isinstance(data, dict) else data
    return {
        str(r["id"]): {"labels": list(r.get("labels", [])), "paragraphs": list(r.get("paragraphs", []))}
        for r in rows
    }


def _labels_of(rec: dict | list) -> list[dict]:
    """兼容两种输入：load_labels 的新格式（dict）与直接传 label 列表的旧用法。"""
    return rec.get("labels", []) if isinstance(rec, dict) else rec


def _paras_of(rec: dict | list) -> list[str]:
    return rec.get("paragraphs", []) if isinstance(rec, dict) else []


def _norm_spans(rec: dict | list) -> list[tuple[int, str]]:
    """把 (para_idx, span) 归一到 0-based 段索引。

    历史数据存在两种口径：主评测集（holdout 等）为 0-based（有 para_idx=0 实证），
    标注工具导出为 1-based。按 span 实际所在段归一，两种口径可比。
    """
    paras = _paras_of(rec)
    out: list[tuple[int, str]] = []
    for x in _labels_of(rec):
        span = str(x.get("span", ""))
        if not span:
            continue
        pi = int(x.get("para_idx", -1))
        if 0 <= pi < len(paras) and span in paras[pi]:
            idx = pi
        elif 1 <= pi <= len(paras) and span in paras[pi - 1]:
            idx = pi - 1
        else:
            idx = pi  # 无法定位时保留原值，匹配时自然失配
        out.append((idx, span))
    return out


def export_template(source: str | Path, out: str | Path) -> int:
    """只导出稿件正文与 id，labels 留空，避免第二标注者被已有标签锚定。"""
    p = Path(source)
    if p.suffix == ".jsonl":
        rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        data = json.loads(p.read_text(encoding="utf-8"))
        rows = data.get("manuscripts", []) if isinstance(data, dict) else data
    target = Path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as f:
        for r in rows:
            record = {
                "id": r["id"],
                "title": r.get("title", ""),
                "paragraphs": r.get("paragraphs", []),
                "labels": [],
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return len(rows)


def _category_flags(labels: list[dict]) -> set[str]:
    return {str(x.get("category", "")) for x in labels if isinstance(x, dict) and x.get("category")}


def krippendorff_alpha(ann_a: dict[str, list[dict]], ann_b: dict[str, list[dict]]) -> dict:
    """名义尺度 Krippendorff α；单位=稿件，取值=类别是否出现（0/1）。"""
    units = sorted(set(ann_a) & set(ann_b))
    categories = sorted(
        {
            c
            for uid in units
            for c in (_category_flags(_labels_of(ann_a[uid])) | _category_flags(_labels_of(ann_b[uid])))
        }
    )
    if not units or not categories:
        return {"alpha": None, "n_units": len(units), "note": "无共同单位或无类别标注"}

    coincidences: dict[str, list[float]] = {c: [0.0, 0.0] for c in categories}  # [observed, expected]
    for uid in units:
        a_flags = _category_flags(_labels_of(ann_a[uid]))
        b_flags = _category_flags(_labels_of(ann_b[uid]))
        for c in categories:
            vals = [1 if c in a_flags else 0, 1 if c in b_flags else 0]
            m = len(vals)
            if m < 2:
                continue
            n1 = sum(vals)
            n0 = m - n1
            # 单位内一致对（两个标注者取值相同）不计入离散度，故只取交叉对
            observed = 2 * n1 * n0 / (m - 1)
            coincidences[c][0] += observed
    total_assignments = 2 * len(units)
    for c in categories:
        n1 = sum(
            1
            for uid in units
            if c in _category_flags(_labels_of(ann_a[uid])) or c in _category_flags(_labels_of(ann_b[uid]))
        )
        # 期望 coincidences 按两类取值频次估计
        n_c = sum(
            (1 if c in _category_flags(_labels_of(ann_a[uid])) else 0)
            + (1 if c in _category_flags(_labels_of(ann_b[uid])) else 0)
            for uid in units
        )
        n_not = total_assignments - n_c
        coincidences[c][1] += 2 * n_c * n_not / (total_assignments - 1)

    do = sum(v[0] for v in coincidences.values())
    de = sum(v[1] for v in coincidences.values())
    alpha = 1 - do / de if de > 0 else None
    return {
        "alpha": round(alpha, 4) if alpha is not None else None,
        "n_units": len(units),
        "categories": categories,
        "observed_disagreement": round(do, 4),
        "expected_disagreement": round(de, 4),
        "coincidence_by_category": {
            c: {"observed": round(v[0], 4), "expected": round(v[1], 4)} for c, v in coincidences.items()
        },
    }


def span_agreement(ann_a: dict, ann_b: dict) -> dict:
    """span 级：同稿件、同段（口径归一后）、span 完全相等算精确匹配；字符重叠≥50%算重叠匹配。"""
    exact = overlap = a_count = b_count = 0
    per_unit: dict[str, dict] = {}
    for uid in sorted(set(ann_a) & set(ann_b)):
        a = _norm_spans(ann_a[uid])
        b = _norm_spans(ann_b[uid])
        a_count += len(a)
        b_count += len(b)
        used: set[int] = set()
        matched: list[str] = []
        for pi, span in a:
            best: int | None = None
            for j, (pj, other) in enumerate(b):
                if j in used or pj != pi or not other:
                    continue
                if other == span:
                    best = j
                    break
                # 连续公共子串 ≥ 较短 span 的一半才算重叠匹配
                common = SequenceMatcher(None, span, other).find_longest_match().size
                if common >= 0.5 * min(len(span), len(other)):
                    best = j if best is None or len(other) < len(b[j][1]) else best
            if best is not None:
                used.add(best)
                exact += 1 if b[best][1] == span else 0
                overlap += 1
                matched.append(span)
        per_unit[uid] = {
            "a": len(a),
            "b": len(b),
            "matched": len(matched),
            "matched_spans": matched,
        }
    return {
        "a_labels": a_count,
        "b_labels": b_count,
        "exact_matches": exact,
        "overlap_matches": overlap,
        "exact_rate": round(exact / max(1, a_count), 4),
        "overlap_rate": round(overlap / max(1, a_count), 4),
        "note": "para_idx 已按 span 实际所在段归一到 0-based（主集为 0-based、标注工具为 1-based）",
        "per_unit": per_unit,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--a", required=True, help="第一标注者文件（jsonl 或 json）")
    ap.add_argument("--b", help="第二标注者文件（jsonl 或 json）；未提供则只导出模板")
    ap.add_argument("--export", help="导出待填写模板到该路径")
    ap.add_argument("--out", help="计算结果 JSON 输出路径")
    args = ap.parse_args()

    if args.export:
        n = export_template(args.a, args.export)
        print(f"已导出 {n} 条待标注单位到 {args.export}；labels 留空。未录入前不计算 α。")
        return
    if not args.b:
        ap.error("需要 --b 或 --export 之一")

    a, b = load_labels(args.a), load_labels(args.b)
    result = {
        "note": "类别级 Krippendorff α + span 级匹配率；第二标注者须为真人独立标注",
        "iaa": krippendorff_alpha(a, b),
        "span": span_agreement(a, b),
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
