"""一键修订稿：对"规则可安全替换"的发现（replace_with 非空）生成修订后稿件。

原则：
- 只自动应用词库中明确标注 replace_with 的词形替换（编辑可直接采纳的确定性修正）；
- span 重叠的发现只应用第一条，避免连环替换错位；
- 全角数字（FMT-009）做动态半角转换；
- A 级与语义类发现不自动修改，保留人工处理。
"""

from __future__ import annotations

from api.schemas import Finding, Paragraph

_FULL2HALF = str.maketrans("０１２３４５６７８９", "0123456789")


def is_auto_fixable(f: Finding) -> bool:
    if f.severity == "A":
        return False  # 重大差错必须人工确认；invariant 由代码强制，不依赖词库数据
    if f.rule_id == "FMT-009":
        return True
    return bool(f.replace_with) and f.source == "rule"


def replacement_of(f: Finding) -> str:
    if f.rule_id == "FMT-009":
        return f.text.translate(_FULL2HALF)
    return f.replace_with or ""


def build_revised(
    paragraphs: list[Paragraph], findings: list[Finding]
) -> tuple[list[str], int, list[dict]]:
    """返回（修订后段落文本列表, 自动修正数, 变更位置列表）。

    变更位置以修订后文本坐标记录（docx 红色标注用）：
    [{para_idx, start, end, from, to}]
    """
    texts = [p.text for p in paragraphs]
    changes: list[dict] = []
    by_para: dict[int, list[Finding]] = {}
    for f in findings:
        if is_auto_fixable(f):
            by_para.setdefault(f.para_idx, []).append(f)

    applied = 0
    for para_idx, items in by_para.items():
        if para_idx < 0 or para_idx >= len(texts):
            continue
        src = texts[para_idx]
        out: list[str] = []
        out_len = 0
        cursor = 0
        # 从左到右应用，坐标直接用“最终文本”的累计长度，避免变长替换后整体错位
        for f in sorted(items, key=lambda x: x.start):
            start, end = f.start, f.end
            if start < cursor:
                continue  # 与已应用替换重叠
            if end > len(src) or src[start:end] != f.text:
                continue  # 位置校验失败（如分析后文本被外部改动）
            rep = replacement_of(f)
            if not rep and f.rule_id != "FMT-009":
                continue
            out.append(src[cursor:start])
            out_len += start - cursor
            out.append(rep)
            changes.append(
                {
                    "para_idx": para_idx,
                    "start": out_len,
                    "end": out_len + len(rep),
                    "from": f.text,
                    "to": rep,
                }
            )
            out_len += len(rep)
            cursor = end
            applied += 1
        out.append(src[cursor:])
        texts[para_idx] = "".join(out)
    return texts, applied, changes
