"""公网部署后巡检脚本（对齐契约眼 availability_check 模式）。

用法：
  python scripts/verify_public.py --base-url https://xxx.app.workbuddy.host --code <口令> [--label 部署后]

检查项（13 项）：
  1 健康检查（llm_mode 与预期一致）
  2 元信息（版本/词库/语料规模）
  3 门禁：无凭证访问业务端点 401
  4 门禁：/api/docs 受保护（401）
  5 ?code= 直链放行
  6 样例列表
  7 样例审校（真实 LLM 时耗时 >1s）
  8 报告获取（含依据）
  9 修订稿端点
  10 审校问答（llm 模式）/离线拒绝（offline 模式）
  11 语料检索
  12 docx 导出（PK 魔数）
  13 非法类型 400
"""

from __future__ import annotations

import argparse
import json
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--code", required=True, help="评审访问口令")
    ap.add_argument("--sharecode", default="", help="平台分享校验码（链接 ?sharecode= 后的值）")
    ap.add_argument("--label", default="部署后")
    ap.add_argument("--expect-llm", choices=["llm", "offline"], default="llm")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    # sharecode 是平台级校验，需附加到每个请求；门禁口令仅在需要时通过 ?code= 传入
    default_params = {"sharecode": args.sharecode} if args.sharecode else {}
    c = httpx.Client(trust_env=False, timeout=180, params=default_params)
    results: list[tuple[bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((ok, name))
        print(f"{'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail and not ok else ""))

    r = c.get(f"{base}/api/health")
    check("1 健康检查", r.status_code == 200 and r.json().get("status") == "ok", r.text[:120])
    mode = r.json().get("llm_mode") if r.status_code == 200 else ""
    check(f"1b 引擎模式={args.expect_llm}", mode == args.expect_llm, f"实际 {mode}")

    r = c.get(f"{base}/api/meta")
    ok = r.status_code == 200 and r.json().get("corpus_size", 0) > 0
    check("2 元信息", ok, r.text[:120])

    # 401=需要凭证；429=凭证失败次数过多被限流。两者都代表访问被拒绝。
    r = c.get(f"{base}/api/samples")
    check("3 无凭证业务端点拒绝(401/429)", r.status_code in (401, 429), str(r.status_code))

    r = c.get(f"{base}/api/docs")
    check("4 /api/docs 受保护(401/429)", r.status_code in (401, 429), str(r.status_code))

    r = c.get(f"{base}/api/samples", params={"code": args.code})
    check("5 ?code= 直链放行", r.status_code == 200, r.text[:120])
    samples = r.json().get("samples", []) if r.status_code == 200 else []
    check("6 样例列表", len(samples) >= 3)

    t0 = time.time()
    r = c.post(
        f"{base}/api/analyze_sample",
        json={"sample_id": "S01-校园科技节简报"},
        params={"code": args.code},
    )
    elapsed = time.time() - t0
    ok = r.status_code == 200
    check("7 样例审校", ok, r.text[:200])
    if ok:
        rid = r.json()["report_id"]
        if args.expect_llm == "llm":
            check(f"7b 真实 LLM 耗时>1s（实测 {elapsed:.1f}s）", elapsed > 1.0)
        r = c.get(f"{base}/api/report/{rid}", params={"code": args.code})
        fnd = r.json().get("findings", []) if r.status_code == 200 else []
        check(
            "8 报告获取含依据",
            r.status_code == 200 and all(f.get("basis_quote") for f in fnd),
            r.text[:200],
        )
        r = c.get(f"{base}/api/report/{rid}/revised", params={"code": args.code})
        check("9 修订稿端点", r.status_code == 200 and "applied" in r.json(), r.text[:160])
        if args.expect_llm == "llm":
            r = c.post(
                f"{base}/api/report/{rid}/chat",
                json={"question": "重大差错的依据是什么？"},
                params={"code": args.code},
            )
            check(
                "10 审校问答",
                r.status_code == 200 and bool(r.json().get("answer", "").strip()),
                r.text[:160],
            )
        else:
            r = c.post(
                f"{base}/api/report/{rid}/chat", json={"question": "x"}, params={"code": args.code}
            )
            check("10 离线模式问答拒绝 400", r.status_code == 400)

    r = c.get(f"{base}/api/corpus/search", params={"q": "概数", "code": args.code})
    check("11 语料检索", r.status_code == 200 and len(r.json().get("results", [])) >= 1)

    if "rid" in dir():
        r = c.get(f"{base}/api/report/{rid}/export", params={"fmt": "docx", "code": args.code})
        check("12 docx 导出（PK 魔数）", r.status_code == 200 and r.content[:2] == b"PK")

    r = c.post(
        f"{base}/api/analyze",
        files={"file": ("x.exe", b"MZ", "application/octet-stream")},
        params={"code": args.code},
    )
    check("13 非法类型 400", r.status_code == 400)

    ok_all = all(ok for ok, _ in results)
    print(
        f"\n[{args.label}] {len(results)} 项检查：{sum(ok for ok, _ in results)} 通过 / "
        f"{sum(not ok for ok, _ in results)} 失败 → 总体 {'PASS' if ok_all else 'FAIL'}"
    )
    raise SystemExit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
