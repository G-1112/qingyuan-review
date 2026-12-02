"""融合去重：规则引擎 ∪ LLM 审校结果。

策略（精确率优先）：
- 同段、同类目组、span 重叠 ≥ 50%（短者）视为同一差错；
- 规则命中优先保留（词库/规则有明确依据），LLM 佐证不计重复；
- LLM 独有发现保留其自身严重度与依据。
"""

from __future__ import annotations

from api.schemas import Finding

CATEGORY_GROUP = {
    "易错词": "词语类",
    "词语误用": "词语类",
    "禁用词与规范用语": "规范类",
    "导向与表述规范": "规范类",
    "标点与格式": "格式类",
    "数字与计量": "格式类",
    "语法搭配": "语法类",
    "事实性存疑": "事实类",
    "表述优化": "优化类",
    "提示": "优化类",
    "称谓与专名": "规范类",
}


def _group(category: str) -> str:
    return CATEGORY_GROUP.get(category, category)


def _overlap(a: Finding, b: Finding) -> bool:
    if a.para_idx != b.para_idx:
        return False
    lo = max(a.start, b.start)
    hi = min(a.end, b.end)
    inter = max(0, hi - lo)
    if inter == 0:
        return False
    shorter = min(a.end - a.start, b.end - b.start) or 1
    return inter / shorter >= 0.5


def _span_inter(a: Finding, b: Finding) -> int:
    if a.para_idx != b.para_idx:
        return 0
    return max(0, min(a.end, b.end) - max(a.start, b.start))


def fuse(rule_findings: list[Finding], llm_findings: list[Finding]) -> list[Finding]:
    merged: list[Finding] = list(rule_findings)
    corroborated = 0
    for lf in llm_findings:
        # 同类目组且 span 重叠 → 规则版本优先
        dup = any(_group(rf.category) == _group(lf.category) and _overlap(rf, lf) for rf in merged)
        if dup:
            corroborated += 1
            continue
        # 规则优先区：LLM 发现与任一规则命中 span 重叠足够深 → 并入规则命中
        # （同一位置只出一条结论，避免"同一差错报两次"；LLM 更严重则升级规则命中）
        host = next(
            (
                rf
                for rf in merged
                if rf.source == "rule"
                and _span_inter(rf, lf) >= max(1, (len(rf.text) + 1) // 2)
            ),
            None,
        )
        if host is not None:
            # 仅允许"升级为重大差错"（A）：C 提示保持提示级，避免LLM意见放大噪音
            if lf.severity == "A" and host.severity != "A":
                host.severity = "A"
            if lf.basis and not host.basis:
                host.basis = lf.basis
                host.basis_quote = lf.basis_quote
            corroborated += 1
            continue
        merged.append(lf)

    # 稳定排序：按段落与位置；段落级提示（start==end==0 类）放最后
    def sort_key(f: Finding):
        para_level = f.start == 0 and f.end <= 1
        return (f.para_idx, 1 if para_level else 0, f.start, f.end)

    merged.sort(key=sort_key)
    for i, f in enumerate(merged):
        f.finding_id = f"F{i + 1:03d}"
    return merged
