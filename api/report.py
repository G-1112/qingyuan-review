"""审校报告构建与导出（Markdown / docx）。"""

from __future__ import annotations

import io
from datetime import datetime

from api.schemas import Finding, Paragraph, Report, ReviewStats

SEVERITY_LABEL = {"A": "重大差错", "B": "一般差错", "C": "提示建议"}
_SEV_RGB = {"A": (192, 0, 0), "B": (191, 111, 0), "C": (0, 112, 192)}


def build_report(
    report_id: str,
    filename: str,
    file_type: str,
    paragraphs: list[Paragraph],
    findings: list[Finding],
    *,
    llm_mode: str,
    llm_calls: int,
    elapsed_ms: int,
    guard_suppressed: int,
    agent_trajectory: list[dict] | None = None,
    auto_fixable: int = 0,
    llm_failed_paragraphs: int = 0,
    basis_coverage: float = 0.0,
    input_paragraphs: int = 0,
    reviewed_paragraphs: int = 0,
    input_chars: int = 0,
    reviewed_chars: int = 0,
    truncated_paragraphs: int = 0,
    truncated_chars: int = 0,
    truncated: bool = False,
    coverage: float = 1.0,
) -> Report:
    title = next((p.text for p in paragraphs if p.is_title), "")
    by_sev: dict[str, int] = {"A": 0, "B": 0, "C": 0}
    by_cat: dict[str, int] = {}
    by_src: dict[str, int] = {}
    for f in findings:
        by_sev[f.severity] = by_sev.get(f.severity, 0) + 1
        by_cat[f.category] = by_cat.get(f.category, 0) + 1
        by_src[f.source] = by_src.get(f.source, 0) + 1
    stats = ReviewStats(
        paragraphs=len(paragraphs),
        findings_total=len(findings),
        by_severity=by_sev,
        by_category=by_cat,
        by_source=by_src,
        guard_suppressed=guard_suppressed,
        llm_calls=llm_calls,
        elapsed_ms=elapsed_ms,
        auto_fixable=auto_fixable,
        llm_failed_paragraphs=llm_failed_paragraphs,
        basis_coverage=basis_coverage,
        input_paragraphs=input_paragraphs or len(paragraphs),
        reviewed_paragraphs=reviewed_paragraphs or len(paragraphs),
        input_chars=input_chars,
        reviewed_chars=reviewed_chars,
        truncated_paragraphs=truncated_paragraphs,
        truncated_chars=truncated_chars,
        truncated=truncated,
        coverage=coverage,
    )
    return Report(
        report_id=report_id,
        filename=filename,
        file_type=file_type,
        created_at=datetime.now().isoformat(timespec="seconds"),
        llm_mode=llm_mode,
        title=title,
        paragraphs=paragraphs,
        findings=findings,
        stats=stats,
        agent_trajectory=agent_trajectory or [],
    )


def export_markdown(report: Report) -> str:
    lines: list[str] = []
    lines.append(f"# 清源审校报告 · {report.title or report.filename}")
    lines.append("")
    lines.append(
        f"- 文件：{report.filename}　|　审校时间：{report.created_at}　|　模式：{report.llm_mode}"
    )
    s = report.stats
    lines.append(
        f"- 差错统计：共 {s.findings_total} 处"
        f"（A 重大 {s.by_severity.get('A', 0)} / B 一般 {s.by_severity.get('B', 0)}"
        f" / C 提示 {s.by_severity.get('C', 0)}），护栏豁免 {s.guard_suppressed} 处，"
        f"可自动修正 {s.auto_fixable} 处，"
        f"LLM 调用 {s.llm_calls} 次，耗时 {s.elapsed_ms} ms"
    )
    if report.agent_trajectory:
        lines.append(f"- 复审 Agent 工具轨迹：{len(report.agent_trajectory)} 次调用")
    if s.truncated:
        lines.append(
            f"- **覆盖范围提示**：原文 {s.input_paragraphs} 段 / {s.input_chars} 字，"
            f"实际审校 {s.reviewed_paragraphs} 段 / {s.reviewed_chars} 字"
            f"（覆盖率 {s.coverage:.1%}；丢弃 {s.truncated_paragraphs} 段，"
            f"截去 {s.truncated_chars} 字）"
        )
    lines.append("")
    lines.append("## 一、差错清单")
    lines.append("")
    if not report.findings:
        lines.append("未检出差错（不代表零差错，建议人工复核）。")
    else:
        lines.append("| # | 级别 | 段落 | 原文 | 类别 | 问题与建议 | 依据 | 来源 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for f in report.findings:
            basis = f.basis_quote or (f.basis or "—")
            lines.append(
                f"| {f.finding_id} | {f.severity} {SEVERITY_LABEL[f.severity]} "
                f"| P{f.para_idx + 1} | {f.text[:40]} | {f.category} "
                f"| {f.suggestion} | {basis[:60]} | {f.source} |"
            )
    lines.append("")
    lines.append("## 二、批注全文")
    lines.append("")
    for para in report.paragraphs:
        pf = sorted(
            [f for f in report.findings if f.para_idx == para.para_idx],
            key=lambda x: x.start,
        )
        annotated = ""
        cursor = 0
        for f in pf:
            if f.start < cursor:
                continue
            annotated += para.text[cursor : f.start]
            annotated += f"【{f.severity}｜{f.text}→{f.suggestion[:40]}】"
            cursor = f.end
        annotated += para.text[cursor:]
        prefix = "**" + annotated + "**" if para.is_title else annotated
        lines.append(f"P{para.para_idx + 1}：{prefix}")
        lines.append("")
    lines.append("---")
    lines.append("*本报告由清源审校（可溯源智能审校 Agent）生成；差错分级与依据供参考，最终以人工审校为准。*")
    return "\n".join(lines)


def export_docx(report: Report) -> bytes:
    """报告 docx 导出：差错清单表格 + 批注全文（严重度彩色标注）。"""
    from docx import Document
    from docx.shared import Pt, RGBColor

    def _rgb(sev: str) -> RGBColor:
        r, g, b = _SEV_RGB.get(sev, (64, 64, 64))
        return RGBColor(r, g, b)

    doc = Document()
    doc.add_heading(f"清源审校报告 · {report.title or report.filename}", level=1)
    s = report.stats
    doc.add_paragraph(
        f"文件：{report.filename}｜审校时间：{report.created_at}｜模式：{report.llm_mode}\n"
        f"差错统计：共 {s.findings_total} 处（A 重大 {s.by_severity.get('A', 0)} / "
        f"B 一般 {s.by_severity.get('B', 0)} / C 提示 {s.by_severity.get('C', 0)}），"
        f"护栏豁免 {s.guard_suppressed} 处，可自动修正 {s.auto_fixable} 处，"
        f"LLM 调用 {s.llm_calls} 次，耗时 {s.elapsed_ms} ms"
    )
    if s.truncated:
        doc.add_paragraph(
            f"覆盖范围提示：原文 {s.input_paragraphs} 段 / {s.input_chars} 字，"
            f"实际审校 {s.reviewed_paragraphs} 段 / {s.reviewed_chars} 字"
            f"（覆盖率 {s.coverage:.1%}；丢弃 {s.truncated_paragraphs} 段，"
            f"截去 {s.truncated_chars} 字）。未覆盖部分请人工复核。"
        )

    doc.add_heading("一、差错清单", level=2)
    if report.findings:
        table = doc.add_table(rows=1, cols=7)
        table.style = "Table Grid"
        headers = ("#", "级别", "段落", "原文", "类别", "问题与建议", "依据")
        for i, h in enumerate(headers):
            cell = table.rows[0].cells[i]
            cell.text = h
            for run in cell.paragraphs[0].runs:
                run.bold = True
        for f in report.findings:
            row = table.add_row().cells
            row[0].text = f.finding_id
            row[1].text = f"{f.severity} {SEVERITY_LABEL[f.severity]}"
            row[2].text = f"P{f.para_idx + 1}"
            row[3].text = f.text[:40]
            row[4].text = f.category
            row[5].text = f.suggestion[:80]
            row[6].text = (f.basis_quote or f.basis or "—")[:60]
    else:
        doc.add_paragraph("未检出差错（不代表零差错，建议人工复核）。")

    doc.add_heading("二、批注全文", level=2)
    for para in report.paragraphs:
        pf = sorted(
            [f for f in report.findings if f.para_idx == para.para_idx],
            key=lambda x: x.start,
        )
        p = doc.add_paragraph()
        if para.is_title:
            run = p.add_run(para.text)
            run.bold = True
            continue
        cursor = 0
        for f in pf:
            if f.start < cursor:
                continue
            p.add_run(para.text[cursor : f.start])
            mark = p.add_run(f"{para.text[f.start : f.end]}[{f.severity}]")
            mark.font.color.rgb = _rgb(f.severity)
            mark.bold = True
            mark.font.size = Pt(11)
            cursor = f.end
        p.add_run(para.text[cursor:])

    note = doc.add_paragraph(
        "本报告由清源审校（可溯源智能审校 Agent）生成；差错分级与依据供参考，最终以人工审校为准。"
    )
    for run in note.runs:
        run.italic = True

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def revised_docx(title: str, texts: list[str], changes: list[dict]) -> bytes:
    """自动修正稿 docx 导出：被替换的片段以红色加粗标注。"""
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    doc.add_heading(f"清源审校自动修正稿 · {title or '（无标题）'}", level=1)
    doc.add_paragraph(
        f"共自动应用 {len(changes)} 处确定性修正（红色标注）；语义类建议请对照审校报告人工确认。"
    )
    by_para: dict[int, list[dict]] = {}
    for c in changes:
        by_para.setdefault(c["para_idx"], []).append(c)
    for i, text in enumerate(texts):
        p = doc.add_paragraph()
        cs = sorted(by_para.get(i, []), key=lambda c: c["start"])
        cursor = 0
        for c in cs:
            if c["start"] < cursor:
                continue
            p.add_run(text[cursor : c["start"]])
            run = p.add_run(text[c["start"] : c["end"]])
            run.font.color.rgb = RGBColor(192, 0, 0)
            run.bold = True
            run.font.size = Pt(12)
            cursor = c["end"]
        if cursor < len(text):
            p.add_run(text[cursor:])

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
