"""清源审校 · 数据模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class Finding(BaseModel):
    """一条审校发现（差错）。"""

    finding_id: str = ""
    para_idx: int = Field(ge=0, description="段落序号（0 基）")
    start: int = Field(ge=0, description="段内起始偏移（字符）")
    end: int = Field(gt=0, description="段内结束偏移（不含）")
    text: str = Field(default="", description="命中的原文片段")
    category: str = Field(default="", description="差错类别（禁用词与规范用语/称谓与专名/易错词/标点与格式/数字与计量/语法搭配/词语误用/事实性存疑/表述优化）")
    severity: str = Field(default="B", pattern="^[ABC]$", description="A 重大差错 / B 一般差错 / C 提示建议")
    suggestion: str = Field(default="", description="修改建议")
    basis: str | None = Field(default=None, description="规范依据 id（词库条目 id / 语料条目 id）")
    basis_kind: str | None = Field(default=None, description="依据类型：rule / corpus / format（供前端核对出处）")
    basis_quote: str | None = Field(default=None, description="依据条目的原文引文")
    source: str = Field(default="rule", description="rule / llm / agent")
    rule_id: str | None = None
    confidence: float | None = None
    replace_with: str | None = Field(default=None, description="规则可安全替换的修正词（一键修订稿用）")


class Paragraph(BaseModel):
    para_idx: int
    text: str
    is_title: bool = False


class ReviewStats(BaseModel):
    paragraphs: int = Field(description="实际送审段落数（兼容字段）")
    findings_total: int
    by_severity: dict[str, int]
    by_category: dict[str, int]
    by_source: dict[str, int]
    guard_suppressed: int = 0
    llm_calls: int = 0
    elapsed_ms: int = 0
    auto_fixable: int = 0
    llm_failed_paragraphs: int = Field(default=0, description="LLM 审校失败的段落数（诚实披露）")
    basis_coverage: float = Field(
        default=0.0, description="依据可验证率：带规范出处的差错占比（0–1）"
    )
    # ---- 截断与覆盖率（诚实披露，避免"只看了一部分却像看了全文"）----
    input_paragraphs: int = Field(default=0, description="原始输入段落数")
    reviewed_paragraphs: int = Field(default=0, description="实际审校段落数")
    input_chars: int = Field(default=0, description="原始输入字符数")
    reviewed_chars: int = Field(default=0, description="实际审校字符数")
    truncated_paragraphs: int = Field(default=0, description="因段数上限被丢弃的段落数")
    truncated_chars: int = Field(default=0, description="因单段/总长上限被截掉的字符数")
    truncated: bool = Field(default=False, description="是否存在任何截断")
    coverage: float = Field(default=1.0, description="字符覆盖率：reviewed_chars / input_chars（0–1）")


class Report(BaseModel):
    report_id: str
    filename: str
    file_type: str
    created_at: str
    llm_mode: str = Field(description="llm / degraded（配额耗尽降级）/ offline（无 Key 离线模式）")
    title: str = ""
    paragraphs: list[Paragraph]
    findings: list[Finding]
    stats: ReviewStats
    agent_trajectory: list[dict] = Field(default_factory=list, description="复审 Agent 工具调用轨迹（可审计）")
    cached: bool = Field(default=False, description="是否命中相同稿件缓存（未重新调用 LLM）")


class CorpusEntry(BaseModel):
    id: str
    title: str
    text: str
    source: str
    tags: list[str] = []


class CorpusSearchResult(BaseModel):
    entry: CorpusEntry
    score: float


class CorpusSearchResponse(BaseModel):
    query: str
    results: list[CorpusSearchResult]


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str
    expires_in: int
    username: str


class MetaResponse(BaseModel):
    app: str
    version: str
    llm_mode: str
    llm_model: str
    gate_enabled: bool
    corpus_size: int
    lexicon_size: int
    async_jobs: bool = True
    cache_stats: dict = Field(default_factory=dict)
    job_stats: dict = Field(default_factory=dict)
    budget_stats: dict = Field(default_factory=dict)
