"""对照实验：裸 LLM 基线（同模型、同标注集、无规则引擎、无语料接地）。

目的：量化"检索接地 + 规则引擎 + 复审 Agent"相对裸模型的增益。
口径与 evaluate_accuracy.py 完全一致（复用其 match/summarize/load_split）。

用法（需真实 Key）：
  $env:LLM_API_KEY="sk-..."; python scripts/llm_baseline_ab_test.py --split all --dump docs/_eval_baseline.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api.llm.client import LLMClient  # noqa: E402
from scripts.evaluate_accuracy import load_split, match, summarize  # noqa: E402

BASELINE_SYSTEM = """你是资深媒体审校编辑。请审阅给出的稿件段落，找出其中的差错。

【严重度定义】
- A 重大差错：政治性、导向性、事实性硬伤；
- B 一般差错：错别字、词语误用、语法搭配、标点、数字用法；
- C 提示建议：表述优化、存疑提示（输出时也要给出）。

【输出格式】只输出 JSON（无其它文字）：
{"findings":[{"span":"原文连续片段","category":"类别","severity":"A|B|C","suggestion":"修改建议"}]}
没有问题输出 {"findings":[]}。span 必须是原文中逐字存在的连续片段。"""


async def run_baseline(manuscripts: list[dict]) -> list[dict]:
    from api.parsers.document import parse_document

    llm = LLMClient()
    results = []
    for m in manuscripts:
        paras = parse_document(
            f"{m['id']}.txt", "\n\n".join(m["paragraphs"]).encode("utf-8")
        )
        labels = []
        for lb in m["labels"]:
            if lb.get("kind") in {"error", "semantic", "consistency"}:
                lb = dict(lb)
                lb["_start"] = m["paragraphs"][lb["para_idx"]].find(lb["span"])
                labels.append(lb)
        t0 = time.perf_counter()
        base_calls = llm.calls_made
        preds_all = []
        refusals = 0
        for para in paras:
            try:
                msg = await llm.chat(
                    [
                        {"role": "system", "content": BASELINE_SYSTEM},
                        {"role": "user", "content": para.text},
                    ],
                    force_json=True,
                )
            except Exception as e:  # noqa: BLE001
                # 供应商风控拒答/网络故障：裸模型按 0 检出计，单独统计（本身即证据）
                if "400" in str(e) or "敏感" in str(e):
                    refusals += 1
                continue
            content = (getattr(msg, "content", None) or "").strip()
            try:
                from api.llm.client import extract_json

                data = extract_json(content)
            except Exception:  # noqa: BLE001
                continue
            for item in data.get("findings", []) or []:
                if not isinstance(item, dict):
                    continue
                from api.schemas import Finding

                span = str(item.get("span", "")).strip()
                start = para.text.find(span)
                if start == -1 or not span:
                    continue
                sev = str(item.get("severity", "C")).upper()
                preds_all.append(
                    Finding(
                        para_idx=para.para_idx,
                        start=start,
                        end=start + len(span),
                        text=span,
                        category=str(item.get("category", "")),
                        severity=sev if sev in {"A", "B", "C"} else "C",
                        suggestion=str(item.get("suggestion", "")),
                        source="llm_baseline",
                    )
                )
        elapsed = int((time.perf_counter() - t0) * 1000)
        llm_calls = llm.calls_made - base_calls
        main_preds = [f for f in preds_all if f.severity in {"A", "B"}]
        c_preds = [f for f in preds_all if f.severity == "C"]
        labels_main = [lb for lb in labels if lb["severity"] in {"A", "B"}]
        c_labels = [lb for lb in labels if lb["severity"] == "C"]
        tp_p, tp_l = match(main_preds, labels_main)
        c_tp_p, c_tp_l = match(c_preds, c_labels)
        results.append(
            {
                "id": m["id"],
                "n_labels": len(labels_main),
                "n_preds": len(main_preds),
                "n_tp": len(tp_l),
                "missed": [labels_main[i]["span"] for i in range(len(labels_main)) if i not in tp_l],
                "false_pos": [
                    {"text": main_preds[i].text, "cat": main_preds[i].category,
                     "sev": main_preds[i].severity, "rule": None, "para": main_preds[i].para_idx}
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
                "guard_suppressed": 0,
                "refusals": refusals,
                "llm_calls": llm_calls,
                "elapsed_ms": elapsed,
            }
        )
        print(f"· {m['id']} 完成", flush=True)
    return results


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "holdout", "all"], default="all")
    ap.add_argument("--dump", default="")
    args = ap.parse_args()
    manuscripts = load_split(args.split)
    print(f"裸LLM基线 划分={args.split} 篇数={len(manuscripts)}")
    results = await run_baseline(manuscripts)
    summary = summarize(results)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("\n—— 逐篇明细 ——")
    for r in results:
        print(f"{r['id']}: 标注{r['n_labels']} 检出{r['n_preds']} TP{r['n_tp']}"
              f" | C标注{r['c_labels']} C命中{r['c_tp']} C噪音{r['c_noise']}"
              + (f" 漏:{r['missed']}" if r["missed"] else "")
              + (f" 误:{[(fp['text'], fp['cat']) for fp in r['false_pos']]}" if r["false_pos"] else ""))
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
