"""评测脚本：差错级 Precision / Recall / F1。

口径（与需求分析 §7 一致）：
- 预测 = severity ∈ {A,B} 的发现（C 级提示不进入 P/R，单独统计误报密度）；
- 标签 = evalset 中 kind ∈ {error, semantic} 的标注（trap 不产生标签）；
- 匹配 = 同段落且 span 重叠 ≥ 50% 标注长度；
- 附严重度一致率（TP 中预测严重度 == 标注严重度的比例）。

用法：
  python scripts/evaluate_accuracy.py --engine rule   --split all --dump docs/_eval_rule.json
  python scripts/evaluate_accuracy.py --engine full   --split dev  --dump docs/_eval_full_dev.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
EVAL_DIR = ROOT / "data" / "evalset"


def load_split(split: str) -> list[dict]:
    names: list[str]
    if split == "extension":
        # 扩展评测集：单独报告，不并入 dev/holdout（保持盲测纪律）
        return json.loads(
            (EVAL_DIR / "extension.json").read_text(encoding="utf-8")
        )["manuscripts"]
    if split == "all":
        names = []
        for part in ("dev", "holdout"):
            names.extend(
                json.loads((EVAL_DIR / "split.json").read_text(encoding="utf-8"))[part]
            )
    else:
        names = json.loads((EVAL_DIR / "split.json").read_text(encoding="utf-8"))[split]
    by_id = {}
    with (EVAL_DIR / "manuscripts.json").open(encoding="utf-8") as f:
        for m in json.loads(f.read())["manuscripts"]:
            by_id[m["id"]] = m
    return [by_id[n] for n in sorted(set(names))]


PARA_LEVEL_RULES = {"FMT-005", "FMT-006", "FMT-007"}


def match(preds: list, labels: list[dict]) -> tuple[set[int], set[int]]:
    """返回 (TP 预测下标, TP 标注下标)。

    匹配规则：同段落且重叠 ≥ 50% * min(标注长, 预测长)；
    段级伪发现（括号/书名号/引号配对检查）与同段的"标点与格式"标注直接配对。
    """
    tp_p: set[int] = set()
    tp_l: set[int] = set()
    for pi, pr in enumerate(preds):
        if pr.rule_id in PARA_LEVEL_RULES and pr.start == 0:
            for li, lb in enumerate(labels):
                if li in tp_l or pr.para_idx != lb["para_idx"]:
                    continue
                if lb["category"] == "标点与格式":
                    tp_p.add(pi)
                    tp_l.add(li)
                    break
            continue
        for li, lb in enumerate(labels):
            if li in tp_l or pr.para_idx != lb["para_idx"]:
                continue
            lo = lb["_start"]
            hi = lo + len(lb["span"])
            inter = max(0, min(pr.end, hi) - max(pr.start, lo))
            if inter and inter / min(len(lb["span"]), pr.end - pr.start) >= 0.5:
                tp_p.add(pi)
                tp_l.add(li)
                break
    return tp_p, tp_l


async def run_engine(engine: str, manuscripts: list[dict]) -> list[dict]:
    from api.config import get_settings
    from api.pipeline import ReviewPipeline
    from api.rules.engine import RuleEngine

    results = []
    if engine == "full":
        pipe = ReviewPipeline()
        assert pipe.settings.llm_enabled, "full 引擎需要 LLM_API_KEY"
    for m in manuscripts:
        labels = []
        for lb in m["labels"]:
            if lb.get("kind") in {"error", "semantic", "consistency"}:
                lb = dict(lb)
                lb["_start"] = m["paragraphs"][lb["para_idx"]].find(lb["span"])
                assert lb["_start"] >= 0, f"{m['id']} span 定位失败"
                labels.append(lb)
        t0 = time.perf_counter()
        if engine == "rule":
            engine_obj = RuleEngine()
            from api.parsers.document import parse_document

            paras = parse_document(f"{m['id']}.txt", "\n\n".join(m["paragraphs"]).encode("utf-8"))
            preds_all, suppressed = engine_obj.check(paras)
            llm_calls = 0
        else:
            raw = "\n\n".join(m["paragraphs"]).encode("utf-8")
            report = await pipe.analyze(f"{m['id']}.txt", raw)
            preds_all = report.findings
            llm_calls = report.stats.llm_calls
            suppressed = report.stats.guard_suppressed
        elapsed = int((time.perf_counter() - t0) * 1000)
        main_preds = [f for f in preds_all if f.severity in {"A", "B"}]
        c_preds = [f for f in preds_all if f.severity == "C"]
        labels_main = [lb for lb in labels if lb["severity"] in {"A", "B"}]
        tp_p, tp_l = match(main_preds, labels_main)
        c_labels = [lb for lb in labels if lb["severity"] == "C"]
        c_tp_p, c_tp_l = match(c_preds, c_labels)
        results.append(
            {
                "id": m["id"],
                "n_labels": len(labels_main),
                "n_preds": len(main_preds),
                "n_tp": len(tp_l),
                "tp_pred_idx": sorted(tp_p),
                "tp_label_idx": sorted(tp_l),
                "missed": [labels_main[i]["span"] for i in range(len(labels_main)) if i not in tp_l],
                "false_pos": [
                    {"text": main_preds[i].text, "cat": main_preds[i].category, "sev": main_preds[i].severity,
                     "rule": main_preds[i].rule_id, "para": main_preds[i].para_idx}
                    for i in range(len(main_preds)) if i not in tp_p
                ],
                "sev_agree": [
                    {"label": labels_main[i]["severity"], "pred": main_preds[p].severity}
                    for i, p in zip(sorted(tp_l), sorted(tp_p))
                ],
                "c_labels": len(c_labels),
                "c_tp": len(c_tp_l),
                "c_preds": len(c_preds),
                "c_noise": len(c_preds) - len(c_tp_l),
                "guard_suppressed": suppressed,
                "llm_calls": llm_calls,
                "elapsed_ms": elapsed,
            }
        )
    return results


def summarize(results: list[dict]) -> dict:
    def prf(res, key_l, key_tp, key_p):
        n_lb = sum(r[key_l] for r in res)
        n_tp = sum(r[key_tp] for r in res)
        n_pred = sum(r[key_p] for r in res)
        p = n_tp / n_pred if n_pred else 0.0
        rec = n_tp / n_lb if n_lb else 0.0
        f1 = 2 * p * rec / (p + rec) if (p + rec) else 0.0
        return round(p, 4), round(rec, 4), round(f1, 4), n_lb, n_tp, n_pred

    p, rec, f1, n_lb, n_tp, n_pred = prf(results, "n_labels", "n_tp", "n_preds")
    cp, crec, cf1, c_lb, c_tp, c_pred = prf(results, "c_labels", "c_tp", "c_preds")
    agree = [a for r in results for a in r["sev_agree"]]
    sev_acc = sum(a["label"] == a["pred"] for a in agree) / len(agree) if agree else 0.0
    return {
        "labels": n_lb,
        "tp": n_tp,
        "preds": n_pred,
        "precision": p,
        "recall": rec,
        "f1": f1,
        "severity_accuracy": round(sev_acc, 4),
        "false_pos_total": n_pred - n_tp,
        "c_metrics": {
            "labels": c_lb,
            "tp": c_tp,
            "preds": c_pred,
            "precision": cp,
            "recall": crec,
            "f1": cf1,
            "noise_total": c_pred - c_tp,
        },
        "llm_calls_total": sum(r["llm_calls"] for r in results),
        "elapsed_ms_total": sum(r["elapsed_ms"] for r in results),
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", choices=["rule", "full"], required=True)
    ap.add_argument("--split", choices=["dev", "holdout", "all", "extension"], default="all")
    ap.add_argument("--dump", default="")
    args = ap.parse_args()

    manuscripts = load_split(args.split)
    print(f"引擎={args.engine} 划分={args.split} 篇数={len(manuscripts)}")
    t0 = time.perf_counter()
    results = await run_engine(args.engine, manuscripts)
    summary = summarize(results)
    summary["wall_ms"] = int((time.perf_counter() - t0) * 1000)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("\n—— 逐篇明细 ——")
    for r in results:
        flag = "✓" if not r["missed"] and not r["false_pos"] else ("△" if not r["missed"] else "✗")
        print(f"{flag} {r['id']}: 标注{r['n_labels']} 检出{r['n_preds']} TP{r['n_tp']}"
              f" | C标注{r['c_labels']} C命中{r['c_tp']} C噪音{r['c_noise']} | {r['elapsed_ms']}ms"
              + (f" 漏:{r['missed']}" if r["missed"] else "")
              + (f" 误:{[(fp['text'], fp['rule'] or fp['cat']) for fp in r['false_pos']]}" if r["false_pos"] else ""))
    if args.dump:
        out = ROOT / args.dump
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        print(f"\n✓ 已保存 {out}")


if __name__ == "__main__":
    asyncio.run(main())
