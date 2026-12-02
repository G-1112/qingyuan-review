"""规则引擎：词库匹配 + 格式规则，均带误报护栏。

设计原则（继承团队已验证经验）：精确率优先。
- 词库条目可配 guards：命中位置附近出现护栏词（引述/教学语境）时豁免不报；
- 格式规则内置护栏（如数字、缩写、文件扩展名等上下文判断）；
- 任何被护栏抑制的命中都计数上报（guard_suppressed），保持透明可审计。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from api.config import LEXICON_DIR
from api.schemas import Finding, Paragraph

DEFAULT_GUARD_WINDOW = 12


@dataclass
class LexiconEntry:
    id: str
    category: str
    severity: str
    type: str  # literal / regex
    pattern: str
    suggestion: str
    source: str
    guards: list[str] = field(default_factory=list)
    replace_with: str | None = None  # 仅限词形替换安全项：一键修订稿用
    compiled: re.Pattern | None = None


@lru_cache(maxsize=2)
def load_lexicon(path_str: str | None = None) -> tuple[list[LexiconEntry], list[str], int]:
    """加载词库（缓存）。返回（条目列表, 默认护栏, 护栏窗口）。"""
    path = Path(path_str) if path_str else LEXICON_DIR / "entries.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    defaults = data.get("default_guards", [])
    window = int(data.get("guard_window", DEFAULT_GUARD_WINDOW))
    entries: list[LexiconEntry] = []
    for raw in data.get("entries", []):
        entry = LexiconEntry(
            id=raw["id"],
            category=raw["category"],
            severity=raw["severity"],
            type=raw.get("type", "literal"),
            pattern=raw["pattern"],
            suggestion=raw["suggestion"],
            source=raw["source"],
            guards=raw.get("guards", []),
            replace_with=raw.get("replace_with"),
        )
        if entry.type == "regex":
            entry.compiled = re.compile(entry.pattern)
        entries.append(entry)
    return entries, defaults, window


class RuleEngine:
    """对段落列表执行词库与格式规则检测。"""

    def __init__(self, lexicon_path: str | None = None) -> None:
        self.entries, self.default_guards, self.guard_window = load_lexicon(lexicon_path)
        self._guard_res = [
            re.compile(g) for g in self.default_guards if g.strip()
        ]
        self.suppressed_count = 0

    # ---- 主入口 ----

    def check(self, paragraphs: list[Paragraph]) -> tuple[list[Finding], int]:
        findings: list[Finding] = []
        self.suppressed_count = 0
        self.suppressed_spans: list[tuple[int, int, int]] = []  # (para_idx, start, end)
        for para in paragraphs:
            text = para.text
            findings.extend(self._check_lexicon(para, text))
            findings.extend(self._check_format_rules(para, text))
        # 段级伪发现（配对检查等）不参与 span 去重
        pseudo = [f for f in findings if f.rule_id in {"FMT-005", "FMT-006", "FMT-007"}]
        real = [f for f in findings if f.rule_id not in {"FMT-005", "FMT-006", "FMT-007"}]
        findings = self._dedup(real) + pseudo
        findings.sort(key=lambda f: (f.para_idx, 1 if (f.end <= 1 and f.start == 0) else 0, f.start, f.end))
        return findings, self.suppressed_count

    @staticmethod
    def _dedup(findings: list[Finding]) -> list[Finding]:
        """规则级去重：同段内 span 相互包含的发现只保留覆盖更长者（严重度高者优先）。"""
        sev_rank = {"A": 0, "B": 1, "C": 2}
        ordered = sorted(
            findings,
            key=lambda f: (f.para_idx, -(f.end - f.start), f.start, sev_rank.get(f.severity, 9)),
        )
        kept: list[Finding] = []
        for f in ordered:
            contained = any(
                k.para_idx == f.para_idx
                and k.start <= f.start
                and f.end <= k.end
                and (
                    (k.end - k.start) > (f.end - f.start)
                    or (k.start == f.start and k.end == f.end)
                )
                for k in kept
            )
            if contained:
                continue
            kept.append(f)
        kept.sort(key=lambda f: (f.para_idx, f.start, f.end))
        return kept

    # ---- 词库匹配 ----

    def _guard_hit(self, text: str, start: int, end: int, entry: LexiconEntry) -> bool:
        if entry.severity == "A":
            # A 级禁用词不能被"参考/据/介绍"等宽泛护栏词豁免：
            # 只有显式引号引述、或明确的纠错元话语（"是旧称/应称…"）才是教学语境。
            before = text[max(0, start - 4) : start]
            after = text[end : end + 12]
            quoted = bool(re.search(r"[“\"「‘']", before)) and bool(
                re.search(r"[”\"」’']", after)
            )
            meta_discourse = bool(
                re.search(r"(错误表述|旧称|禁用词|不规范|误用)", before + after)
                or re.search(r"(应称|应改为|应作|规范要求)", after)
            )
            if quoted or meta_discourse:
                return True
            # 条目专属护栏仍然有效（如 BT-008 的"依法判决/已判决/获刑"），
            # 只屏蔽宽泛默认护栏对 A 级的误豁免。
            lo_a = max(0, start - self.guard_window)
            hi_a = min(len(text), end + self.guard_window)
            ctx_a = text[lo_a:hi_a]
            return any(re.search(g, ctx_a) for g in entry.guards)
        lo = max(0, start - self.guard_window)
        hi = min(len(text), end + self.guard_window)
        context = text[lo:hi]
        for g in self._guard_res:
            if g.search(context):
                return True
        for g in entry.guards:
            if re.search(g, context):
                return True
        return False

    def _check_lexicon(self, para: Paragraph, text: str) -> list[Finding]:
        findings: list[Finding] = []
        for entry in self.entries:
            spans: list[tuple[int, int]] = []
            if entry.type == "literal":
                start = text.find(entry.pattern)
                while start != -1:
                    spans.append((start, start + len(entry.pattern)))
                    start = text.find(entry.pattern, start + len(entry.pattern))
            else:
                assert entry.compiled is not None
                for m in entry.compiled.finditer(text):
                    spans.append((m.start(), m.end()))
            for start, end in spans:
                if self._guard_hit(text, start, end, entry):
                    self.suppressed_count += 1
                    self.suppressed_spans.append((para.para_idx, start, end))
                    continue
                findings.append(
                    Finding(
                        para_idx=para.para_idx,
                        start=start,
                        end=end,
                        text=text[start:end],
                        category=entry.category,
                        severity=entry.severity,
                        suggestion=entry.suggestion,
                        basis=entry.id,
                        basis_kind="rule",
                        basis_quote=f"{entry.source}",
                        source="rule",
                        rule_id=entry.id,
                        replace_with=entry.replace_with,
                    )
                )
        return findings

    # ---- 格式规则 ----

    def _check_format_rules(self, para: Paragraph, text: str) -> list[Finding]:
        findings: list[Finding] = []

        def add(rule_id, start, end, category, severity, suggestion, source, span=None):
            findings.append(
                Finding(
                    para_idx=para.para_idx,
                    start=start,
                    end=end,
                    text=span if span is not None else text[start:end],
                    category=category,
                    severity=severity,
                    suggestion=suggestion,
                    basis=rule_id,
                    basis_kind="format",
                    basis_quote=source,
                    source="rule",
                    rule_id=rule_id,
                )
            )

        # FR1 重复标点：连续出现同一标点（中英皆查）
        for m in re.finditer(r"([，。！？；：、,,!!;;])\1+", text):
            add(
                "FMT-001",
                m.start(),
                m.end(),
                "标点与格式",
                "B",
                "标点重复使用，应只保留一个。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
            )

        # FR2 中文语境英文省略号（... → ……）
        for m in re.finditer(r"(?<=[\u4e00-\u9fff])\.{3}(?!\d)", text):
            add(
                "FMT-002",
                m.start(),
                m.end(),
                "标点与格式",
                "B",
                "中文省略号规范形式为\"……\"（六个小圆点）。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
            )

        # FR3 中文后英文句号（排除小数、缩写）
        for m in re.finditer(r"[\u4e00-\u9fff]\.(?![\d.\w])", text):
            add(
                "FMT-003",
                m.start() + 1,
                m.end(),
                "标点与格式",
                "B",
                "中文语境应使用中文句号\"。\"。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
            )

        # FR4 中文后英文逗号
        for m in re.finditer(r"[\u4e00-\u9fff],(?!\d)", text):
            add(
                "FMT-004",
                m.start() + 1,
                m.end(),
                "标点与格式",
                "B",
                "中文语境应使用中文逗号\"，\"。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
            )

        # FR5 括号不配对
        if text.count("（") != text.count("）"):
            add(
                "FMT-005",
                0,
                min(len(text), 1),
                "标点与格式",
                "C",
                "本段括号疑不配对，请检查\"（）\"是否成对。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
                span="（括号配对）",
            )

        # FR6 书名号不配对
        if text.count("《") != text.count("》"):
            add(
                "FMT-006",
                0,
                min(len(text), 1),
                "标点与格式",
                "C",
                "本段书名号疑不配对，请检查\"《》\"是否成对。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
                span="《书名号配对》",
            )

        # FR7 引号不配对（段内成对使用的常规情形）
        if text.count("“") != text.count("”"):
            add(
                "FMT-007",
                0,
                min(len(text), 1),
                "标点与格式",
                "C",
                "本段引号疑不配对，请检查\"“”\"是否成对（跨段引用请忽略）。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
                span="“引号配对”",
            )

        # FR8 倍数误用于减少/降低类表述
        for m in re.finditer(
            r"(减少|降低|下降|缩短|提前|减轻)(了)?(约|近|逾|超过|仅)?\d+(\.\d+)?(多)?倍", text
        ):
            add(
                "NUM-05",
                m.start(),
                m.end(),
                "数字与计量",
                "B",
                "倍数一般仅用于增加；表示减少应改用分数或百分比（如\"降低30%\"）。",
                "GB/T 15835—2011《出版物上数字用法》（要点整理）",
            )

        # FR9 相邻汉字数字表概数时中间加顿号（提示级，避免误伤并列列举；教学语境豁免）
        for m in re.finditer(
            r"([一二两三四五六七八九])、([一二两三四五六七八九])(?=[个天年人月日次名件万亿千百])",
            text,
        ):
            context = text[max(0, m.start() - 12) : m.end() + 12]
            if re.search(r"比如|例如|示例|应写|写作|规范|正确|错误|不当|讲解|课堂|专栏|案例", context):
                self.suppressed_count += 1
                self.suppressed_spans.append((para.para_idx, m.start(), m.end()))
                continue
            add(
                "FMT-008",
                m.start(),
                m.end(),
                "标点与格式",
                "C",
                "相邻数字连用表概数时中间不加顿号（如\"三四天\"）；若为并列列举请确认无误。",
                "GB/T 15834—2011《标点符号用法》（要点整理）",
            )

        # FR10 全角数字（出版规范建议半角）
        for m in re.finditer(r"[０-９]+", text):
            add(
                "FMT-009",
                m.start(),
                m.end(),
                "数字与计量",
                "B",
                "应使用半角阿拉伯数字，避免全角数字。",
                "GB/T 15835—2011《出版物上数字用法》（要点整理）",
            )

        return findings
