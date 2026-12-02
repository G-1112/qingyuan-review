export type Severity = "A" | "B" | "C";

export interface Finding {
  finding_id: string;
  para_idx: number;
  start: number;
  end: number;
  text: string;
  category: string;
  severity: Severity;
  suggestion: string;
  basis: string | null;
  basis_kind: string | null;
  basis_quote: string | null;
  source: string;
  rule_id: string | null;
  replace_with: string | null;
}

export interface Paragraph {
  para_idx: number;
  text: string;
  is_title: boolean;
}

export interface ReviewStats {
  paragraphs: number;
  findings_total: number;
  by_severity: Record<string, number>;
  by_category: Record<string, number>;
  by_source: Record<string, number>;
  guard_suppressed: number;
  llm_calls: number;
  elapsed_ms: number;
  auto_fixable: number;
  llm_failed_paragraphs: number;
  basis_coverage: number;
  input_paragraphs?: number;
  reviewed_paragraphs?: number;
  input_chars?: number;
  reviewed_chars?: number;
  truncated_paragraphs?: number;
  truncated_chars?: number;
  truncated?: boolean;
  coverage?: number;
}

export interface EvidenceDetail {
  kind: string;
  id: string;
  title: string;
  category: string;
  severity: string;
  text: string;
  source: string;
  tags: string[];
}

export interface Report {
  report_id: string;
  filename: string;
  file_type: string;
  created_at: string;
  llm_mode: string;
  title: string;
  paragraphs: Paragraph[];
  findings: Finding[];
  stats: ReviewStats;
  agent_trajectory: { tool: string; args: Record<string, unknown> }[];
  cached?: boolean;
}

export interface CorpusEntry {
  id: string;
  title: string;
  text: string;
  source: string;
  tags: string[];
}

export interface CorpusSearchResponse {
  query: string;
  results: { entry: CorpusEntry; score: number }[];
}

export interface Meta {
  app: string;
  version: string;
  llm_mode: string;
  llm_model: string;
  gate_enabled: boolean;
  corpus_size: number;
  lexicon_size: number;
  async_jobs?: boolean;
}

export interface JobItem {
  filename: string;
  status: "queued" | "running" | "done" | "error" | "cancelled";
  progress: number;
  stage: string;
  report_id: string;
  error: string;
  findings: number;
  sevA: number;
}

export interface JobStatus {
  job_id: string;
  // partial：批量任务部分稿件失败的终态
  status: "queued" | "running" | "done" | "partial" | "error" | "cancelled";
  progress: number;
  stage: string;
  filename: string;
  report_id: string;
  error: string;
  items?: JobItem[];
}

export interface SampleInfo {
  id: string;
  filename: string;
  size: number;
}

export const SEVERITY_LABEL: Record<Severity, string> = {
  A: "重大差错",
  B: "一般差错",
  C: "提示建议",
};

export const SEVERITY_COLOR: Record<Severity, string> = {
  A: "bg-red-100 text-red-700 border-red-300",
  B: "bg-amber-100 text-amber-700 border-amber-300",
  C: "bg-sky-100 text-sky-700 border-sky-300",
};

export const SEVERITY_MARK: Record<Severity, string> = {
  A: "bg-red-300/80 decoration-red-600",
  B: "bg-amber-200/80 decoration-amber-600",
  C: "bg-sky-200/60 decoration-sky-500",
};
