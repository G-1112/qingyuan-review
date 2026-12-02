# -*- coding: utf-8 -*-
"""作品方案书 PDF 构建脚本 v2：md → 注入图表/截图 → 打印版 HTML。

用法：python scripts/build_planbook_pdf.py
随后：msedge --headless --print-to-pdf 提交物/作品方案书.pdf 提交物/作品方案书.print.html
"""
import re
from pathlib import Path

import markdown
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "提交物" / "作品方案书.md"
OUT = ROOT / "提交物" / "作品方案书.print.html"
ASSETS = ROOT / "提交物" / "assets"
SHOTS = ROOT / "docs" / "shots"
ASSETS.mkdir(exist_ok=True)


def crop_bottom_whitespace(src: Path, dst: Path, keep_margin: int = 24) -> None:
    """裁掉截图底部空白（最后一行存在明显深色像素视为内容行）。"""
    img = Image.open(src).convert("RGB")
    w, h = img.size
    px = img.load()
    last = 0
    for y in range(h - 1, -1, -1):
        for x in range(0, w, 4):
            r, g, b = px[x, y]
            if r < 200 or g < 200 or b < 200:
                last = y
                break
        if last:
            break
    img.crop((0, 0, w, min(h, last + keep_margin))).save(dst)
    print(f"crop {src.name}: {h} -> {min(h, last + keep_margin)}px")


# ---------- 1) 截图裁剪 ----------
crop_bottom_whitespace(SHOTS / "report_view.png", ASSETS / "fig_report.png")
crop_bottom_whitespace(SHOTS / "home_view.png", ASSETS / "fig_home.png")

# ---------- 2) SVG 架构图 ----------
ARCH_SVG = """
<svg viewBox="0 0 700 470" xmlns="http://www.w3.org/2000/svg" font-family="Microsoft YaHei, sans-serif">
  <defs>
    <marker id="ar" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
      <path d="M0,0 L6,3 L0,6 Z" fill="#64748b"/>
    </marker>
  </defs>
  <!-- 流程框 -->
  """
BOXES = [
    ("稿件输入", "docx / txt / md（上传或内置样例）", "input", ""),
    ("① 解析切分", "段落/句子切分，保留位置信息", "stage", ""),
    ("② 规则引擎", "95 条词库 + 9 条格式规则 + 误报护栏", "rule", "高精度硬差错（A/B 级）"),
    ("③ 语料检索", "字符 bigram TF-IDF，逐段 top-k 规范依据", "stage", ""),
    ("④ LLM 逐段审校", "检索接地 · JSON 约束输出 · 注入防护", "llm", "语义层差错（B/C 级）"),
    ("⑤ 复审 Agent", "受限工具调用：corpus_search / lexicon_lookup", "agent", "确认 / 降级 / 驳回，轨迹留档"),
    ("⑥ 融合去重", "规则∪LLM 去重 + 三级定级（A/B/C）", "stage", ""),
    ("⑦ 审校报告", "批注全文 + 依据引文 + 一键修订稿 + docx 双导出", "output", ""),
]
COLORS = {
    "input": ("#0f2a6b", "#e8eefb", "#b9c4dd"),
    "stage": ("#16337a", "#f4f6fb", "#c9d3e8"),
    "rule": ("#065f46", "#ecfdf5", "#a7d8c4"),
    "llm": ("#1d4ed8", "#e8eefb", "#a5b8e8"),
    "agent": ("#7c2d12", "#fff7ed", "#f0c9a8"),
    "output": ("#312e81", "#eef2ff", "#c3caef"),
}
y = 10
svg_parts = []
for i, (title, note, kind, side) in enumerate(BOXES):
    stroke, fill, _ = COLORS[kind]
    svg_parts.append(
        f'<rect x="60" y="{y}" width="430" height="44" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>'
        f'<text x="80" y="{y + 19}" font-size="14.5" font-weight="700" fill="{stroke}">{title}</text>'
        f'<text x="80" y="{y + 36}" font-size="11" fill="#475569">{note}</text>'
    )
    if side:
        svg_parts.append(
            f'<rect x="512" y="{y + 4}" width="182" height="36" rx="6" fill="#ffffff" stroke="{stroke}" stroke-width="1.1" stroke-dasharray="4 3"/>'
            f'<text x="522" y="{y + 27}" font-size="11" fill="{stroke}">{side}</text>'
            f'<line x1="490" y1="{y + 22}" x2="512" y2="{y + 22}" stroke="{stroke}" stroke-width="1.1" stroke-dasharray="4 3"/>'
        )
    if i < len(BOXES) - 1:
        svg_parts.append(
            f'<line x1="275" y1="{y + 44}" x2="275" y2="{y + 62}" stroke="#64748b" stroke-width="1.4" marker-end="url(#ar)"/>'
        )
    y += 62
ARCH_SVG += "\n".join(svg_parts) + "\n</svg>"

# ---------- 3) 评测对比图 ----------
CHART_SVG = """
<svg viewBox="0 0 700 320" xmlns="http://www.w3.org/2000/svg" font-family="Microsoft YaHei, sans-serif">
"""
GROUPS = [
    ("清源全管线 · holdout 盲测", [("P", 0.962), ("R", 0.962), ("F1", 0.962)], "#1d4ed8"),
    ("清源全管线 · dev", [("P", 1.0), ("R", 1.0), ("F1", 1.0)], "#60a5fa"),
    ("纯规则引擎 · all", [("P", 1.0), ("R", 0.704), ("F1", 0.826)], "#10b981"),
    ("裸 LLM 对照 · all", [("P", 0.451), ("R", 0.775), ("F1", 0.570)], "#f59e0b"),
]
y = 34
parts = [
    '<text x="8" y="18" font-size="14" font-weight="700" fill="#0f2a6b">差错级 Precision / Recall / F1（60 篇标注集，自建）</text>'
]
X0, WBAR = 210, 380
for label, metrics, color in GROUPS:
    parts.append(f'<text x="8" y="{y + 14}" font-size="12.5" fill="#1e293b">{label}</text>')
    for j, (m, v) in enumerate(metrics):
        yy = y + j * 17
        bw = WBAR * v
        parts.append(
            f'<text x="{X0 - 18}" y="{yy + 11}" font-size="11" fill="#475569">{m}</text>'
            f'<rect x="{X0}" y="{yy}" width="{WBAR}" height="11" rx="3" fill="#eef2f7"/>'
            f'<rect x="{X0}" y="{yy}" width="{bw:.0f}" height="11" rx="3" fill="{color}"/>'
            f'<text x="{X0 + WBAR + 8}" y="{yy + 10}" font-size="11" font-weight="600" fill="#1e293b">{v:.3f}</text>'
        )
    y += 62
parts.append('<line x1="' + str(X0) + '" y1="28" x2="' + str(X0) + '" y2="' + str(y - 12) + '" stroke="#94a3b8" stroke-width="1"/>')
CHART_SVG += "\n".join(parts) + "\n</svg>"

# ---------- 4) md -> html ----------
text = SRC.read_text(encoding="utf-8")
lines = text.split("\n")
start = next(i for i, ln in enumerate(lines) if ln.startswith("## "))
body = "\n".join(lines[start:])
html_body = markdown.markdown(body, extensions=["tables", "fenced_code", "sane_lists"])

# 架构图替换 ASCII 流程代码块
arch_pat = re.compile(r"<pre><code>稿件\(docx/txt/md\)[\s\S]*?</pre>", re.M)
assert arch_pat.search(html_body), "未找到架构 ASCII 块"
arch_html = '<div class="figure">' + ARCH_SVG + '<div class="figcap">图 1 ｜ 清源审校五步管线与安全设计</div></div>'
html_body = arch_pat.sub(lambda m: arch_html, html_body, count=1)

# 评测图插入 3.2 表格后
m = re.search(r"(<h3>3\.2 主结果（可一键复现）</h3>[\s\S]*?</table>)", html_body)
assert m, "未找到 3.2 表格"
html_body = html_body.replace(
    m.group(1),
    m.group(1) + '<div class="figure">' + CHART_SVG + '<div class="figcap">图 2 ｜ 主口径评测结果：全管线 vs 规则引擎 vs 裸 LLM</div></div>',
    1,
)

# 截图插入 §五 体验步骤条目之后
m = re.search(r'(<li><strong>体验步骤</strong>：[\s\S]*?</li>)', html_body)
assert m, "未找到体验步骤列表"
figs_html = (
    '<div class="shots">'
    '<figure><img src="assets/fig_report.png" alt="审校报告页"/><figcaption>图 3 ｜ 审校报告：批注全文、分级差错卡与依据引文</figcaption></figure>'
    '<figure><img src="assets/fig_home.png" alt="工作台首页"/><figcaption>图 4 ｜ 工作台：docx/txt/md 上传、内置样例与批量审校入口</figcaption></figure>'
    "</div>"
)
html_body = html_body.replace(m.group(1), m.group(1) + figs_html, 1)

CSS = """
@page { size: A4; margin: 17mm 15mm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei", "PingFang SC", "SimSun", sans-serif;
       font-size: 10.5pt; line-height: 1.6; color: #1a2233; margin: 0; }
h2 { font-size: 13.5pt; margin: 7mm 0 3mm; padding-left: 3mm;
     border-left: 4px solid #1d4ed8; color: #0f2a6b; page-break-after: avoid; }
h3 { font-size: 11.5pt; margin: 5mm 0 2mm; color: #16337a; page-break-after: avoid; }
p { margin: 1.5mm 0; text-align: justify; }
strong { color: #0f2a6b; }
ul, ol { margin: 1.5mm 0; padding-left: 7mm; }
li { margin: 0.8mm 0; }
code { font-family: Consolas, monospace; font-size: 9.5pt; background: #f1f4fb;
       padding: 0.4mm 1.2mm; border-radius: 2px; }
pre { background: #f4f6fb; border: 1px solid #dbe2f0; border-radius: 4px;
      padding: 3mm 3.5mm; font-size: 9pt; line-height: 1.45;
      white-space: pre-wrap; word-wrap: break-word; page-break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 2.5mm 0;
        font-size: 8.8pt; page-break-inside: avoid; }
th { background: #e8eefb; color: #0f2a6b; font-weight: 600; }
th, td { border: 0.6pt solid #b9c4dd; padding: 1.5mm 2mm; text-align: left; vertical-align: top; }
tr:nth-child(even) td { background: #f7f9fd; }
hr { border: none; border-top: 1pt solid #c9d3e8; margin: 5mm 0; }
.figure { margin: 3.5mm 0; page-break-inside: avoid; text-align: center; }
.figure svg { width: 100%; height: auto; }
.figcap { font-size: 9pt; color: #64748b; margin-top: 1.5mm; }
.shots { display: flex; gap: 4mm; margin: 3.5mm 0; page-break-inside: avoid; }
.shots figure { flex: 1; margin: 0; }
.shots img { width: 100%; height: auto; border: 0.8pt solid #c9d3e8; border-radius: 4px; }
.shots figcaption { font-size: 9pt; color: #64748b; margin-top: 1.5mm; }
.kpis { display: flex; gap: 3mm; margin: 4mm 0 5mm; page-break-inside: avoid; }
.kpi { flex: 1; text-align: center; border: 1pt solid #1d4ed8; border-radius: 6px; padding: 3mm 1mm; background: #f4f7fe; }
.kpi .v { font-size: 15pt; font-weight: 700; color: #1d4ed8; }
.kpi .k { font-size: 8.5pt; color: #475569; margin-top: 1mm; }
blockquote { margin: 2mm 0; padding: 1.5mm 4mm; border-left: 3px solid #93a7d4;
             color: #3c4a68; background: #f4f6fb; }
.cover { text-align: center; margin: 0 0 6mm; padding: 6mm 0 5mm;
         border-bottom: 2.2pt solid #1d4ed8; }
.cover .t { font-size: 20pt; font-weight: 700; color: #0d235e; letter-spacing: 1px; line-height: 1.45; }
.cover .st { font-size: 12.5pt; color: #1d4ed8; margin-top: 3mm; letter-spacing: 6px; }
.cover .meta { margin-top: 4.5mm; font-size: 10pt; color: #33415e; line-height: 1.9; }
.cover .meta b { color: #0d235e; }
"""

KPIS = """
<div class="kpis">
  <div class="kpi"><div class="v">0.962</div><div class="k">holdout 盲测 F1（严重度一致率 1.0）</div></div>
  <div class="kpi"><div class="v">100%</div><div class="k">差错依据可溯源（无依据不报）</div></div>
  <div class="kpi"><div class="v">202</div><div class="k">项次工程验证全通过</div></div>
  <div class="kpi"><div class="v">0.792</div><div class="k">跨模型 holdout F1（规则层稳定）</div></div>
</div>
"""

COVER = """
<div class="cover">
  <div class="t">清源审校<br>——面向媒体稿件的可溯源智能审校 Agent</div>
  <div class="st">作 品 方 案 书</div>
  <div class="meta">
    <b>赛事</b>：第二届全国人工智能应用创新大赛 · 人民数据 OPC 创业专项赛<br>
    <b>命题方向</b>：（一）媒体与传播 → 子命题「语料应用与内容审校」<br>
    <b>作品形态</b>：原型 / Demo　　<b>项目阶段</b>：原型<br>
    <b>团队</b>：＜参赛团队名称＞　　<b>日期</b>：2026 年 11 月
  </div>
</div>
"""

page = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>清源审校 · 作品方案书</title><style>{CSS}</style></head>
<body>
{COVER}
{KPIS}
{html_body}
</body></html>"""

OUT.write_text(page, encoding="utf-8")
print("HTML written:", OUT, OUT.stat().st_size, "bytes")
