"""端到端冒烟测试：起真实服务进程 → 全链路 API 验证。

阶段A（无门禁）：健康检查、样例列表、样例审校（含 LLM 时走真实管线）、
报告获取、导出、语料检索、异常输入（400/404）。
阶段B（门禁开启）：401 拦截、登录、会话令牌、?code= 直链。

用法（可带真实 Key 走 LLM 全链路）：
  $env:LLM_API_KEY="sk-..."; python scripts/e2e_smoke.py
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

PORT_A, PORT_B = 8010, 8011
PASS, FAIL = "✓", "✗"
results: list[tuple[bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((ok, name))
    print(f"{PASS if ok else FAIL} {name}" + (f" — {detail}" if detail and not ok else ""))


def wait_health(port: int, timeout: float = 30.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=2)
            if r.status_code == 200:
                return True
        except Exception:  # noqa: BLE001
            time.sleep(0.4)
    return False


def run_phase(port: int, gated: bool, code: str) -> None:
    base = f"http://127.0.0.1:{port}"
    c = httpx.Client(base_url=base, timeout=120)

    if gated:
        # B 组：未认证拦截 → 登录 → 会话访问
        r = c.post("/api/analyze", files={"file": ("a.txt", "内容".encode(), "text/plain")})
        check("B1 门禁拦截 401", r.status_code == 401)
        r = c.post("/api/login", json={"username": "reviewer", "password": "wrong"})
        check("B2 错误口令 401", r.status_code == 401)
        r = c.post("/api/login", json={"username": "reviewer", "password": code})
        check("B3 正确登录", r.status_code == 200, r.text[:120])
        token = r.json().get("token", "")
        r = c.get("/api/corpus/search", params={"q": "标点"}, headers={"X-Review-Session": token})
        check("B4 会话令牌访问", r.status_code == 200)
        r = c.get("/api/corpus/search", params={"q": "标点", "code": code})
        check("B5 ?code= 直链访问", r.status_code == 200)
        bad = token[:-6] + "ffffff"
        r = c.post(
            "/api/analyze_sample",
            json={"sample_id": "S03-城市绿地开放"},
            headers={"X-Review-Session": bad},
        )
        check("B6 篡改令牌被拒 401", r.status_code == 401)
        # 认证后的客户端继续执行 A 组
        c.headers["X-Review-Session"] = token

    r = c.get("/api/health")
    check("A0 健康检查", r.status_code == 200 and r.json()["status"] == "ok")

    r = c.get("/api/meta")
    check(
        "A1 元信息",
        r.status_code == 200 and r.json()["corpus_size"] > 0 and r.json()["lexicon_size"] > 0,
        r.text[:120],
    )
    llm_mode = r.json()["llm_mode"]

    r = c.get("/api/samples")
    check("A2 样例列表", r.status_code == 200 and len(r.json()["samples"]) >= 3, r.text[:120])

    r = c.post("/api/analyze_sample", json={"sample_id": "S01-校园科技节简报"})
    check("A3 样例审校", r.status_code == 200, r.text[:200])
    report_id = r.json()["report_id"] if r.status_code == 200 else ""

    r = c.get(f"/api/report/{report_id}")
    ok = r.status_code == 200
    findings = r.json().get("findings", []) if ok else []
    sev_a = [f for f in findings if f["severity"] == "A"]
    check("A4 报告获取", ok, r.text[:200])
    check(
        "A5 重大差错检出（南朝鲜·A）",
        any("南朝鲜" in f["text"] for f in sev_a),
        f"findings={[(f['severity'], f['text']) for f in findings]}",
    )
    if llm_mode == "llm" and ok:
        check("A6 LLM 调用发生", (r.json()["stats"]["llm_calls"] or 0) > 0)
        check(
            "A6b 依据接地（A 级有依据或规则自带来源）",
            all(f.get("basis_quote") for f in findings),
            f"{[(f['finding_id'], f['basis_quote']) for f in findings if not f.get('basis_quote')]}",
        )

    r = c.get(f"/api/report/{report_id}/export")
    check(
        "A7 报告导出",
        r.status_code == 200 and "清源审校报告" in r.json().get("content", ""),
    )

    r = c.get(f"/api/report/{report_id}/revised")
    ok_rev = r.status_code == 200 and "paragraphs" in r.json()
    check(
        "A7b 修订稿端点",
        ok_rev,
        r.text[:160],
    )
    if ok_rev:
        # 修订稿中不应再出现已被自动修正的词形（南朝鲜无 replace_with，仍会保留）
        rev_j = r.json()
        check("A7c 修订稿字段完整", "applied" in rev_j and "auto_fixable" in rev_j)

    r = c.get("/api/corpus/search", params={"q": "概数 顿号"})
    check("A8 语料检索", r.status_code == 200 and len(r.json()["results"]) >= 1)

    if llm_mode == "llm":
        r = c.post(
            f"/api/report/{report_id}/chat",
            json={"question": "重大差错的依据是什么？"},
        )
        check(
            "A12 审校问答",
            r.status_code == 200 and bool(r.json().get("answer", "").strip()),
            r.text[:160],
        )
    else:
        r = c.post(f"/api/report/{report_id}/chat", json={"question": "测试"})
        check("A12 离线模式问答被拒 400", r.status_code == 400)

    r = c.post("/api/analyze", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    check("A9 非法类型 400", r.status_code == 400)

    r = c.get("/api/report/nonexistent00")
    check("A10 报告不存在 404", r.status_code == 404)

    # docx 真实解析
    from docx import Document

    buf = io.BytesIO()
    doc = Document()
    doc.add_heading("冒烟测试稿件", level=1)
    doc.add_paragraph("他迫不急待地离开现场。")
    doc.add_paragraph("组织方宣布活动截止12月20日。")
    doc.save(buf)
    r = c.post("/api/analyze", files={"file": ("smoke.docx", buf.getvalue(), "application/vnd.ms-word")})
    ok = r.status_code == 200
    rid2 = r.json().get("report_id", "") if ok else ""
    r2 = c.get(f"/api/report/{rid2}") if rid2 else None
    texts = [f["text"] for f in (r2.json()["findings"] if r2 and r2.status_code == 200 else [])]
    check("A11 docx 解析与审校", ok and any("迫不急待" in t for t in texts), r.text[:200])
    c.close()


def start_server(port: int, env_extra: dict) -> subprocess.Popen:
    env = os.environ.copy()
    env.update(env_extra)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "api.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert wait_health(port), f"服务启动失败（端口 {port}）"
    return proc


def main() -> None:
    code = "E2ESMOKE123"
    proc_a = start_server(PORT_A, {"REVIEW_ACCESS_CODE": "", "PORT": str(PORT_A)})
    try:
        run_phase(PORT_A, gated=False, code="")
    finally:
        proc_a.terminate()
        proc_a.wait(timeout=10)

    proc_b = start_server(PORT_B, {"REVIEW_ACCESS_CODE": code, "PORT": str(PORT_B)})
    try:
        run_phase(PORT_B, gated=True, code=code)
    finally:
        proc_b.terminate()
        proc_b.wait(timeout=10)

    ok_all = all(ok for ok, _ in results)
    print(f"\n{len(results)} 项检查：{sum(ok for ok, _ in results)} 通过 / "
          f"{sum(not ok for ok, _ in results)} 失败 → 总体 {'PASS' if ok_all else 'FAIL'}")
    raise SystemExit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
