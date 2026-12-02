import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import type { EvidenceDetail, Finding, Report, Severity } from "./types";
import { SEVERITY_COLOR, SEVERITY_LABEL, SEVERITY_MARK } from "./types";

const PARA_LEVEL_RULES = new Set(["FMT-005", "FMT-006", "FMT-007"]);

function AnnotatedParagraph({
  text,
  findings,
  onPick,
}: {
  text: string;
  findings: Finding[];
  onPick: (f: Finding) => void;
}) {
  const segments = useMemo(() => {
    const inline = findings
      .filter((f) => !PARA_LEVEL_RULES.has(f.rule_id ?? ""))
      .sort((a, b) => a.start - b.start);
    const out: { key: string; text: string; finding?: Finding }[] = [];
    let cursor = 0;
    for (const f of inline) {
      if (f.start < cursor) continue;
      if (f.start > cursor) out.push({ key: `t${cursor}`, text: text.slice(cursor, f.start) });
      out.push({ key: f.finding_id, text: text.slice(f.start, f.end), finding: f });
      cursor = f.end;
    }
    if (cursor < text.length) out.push({ key: `t${cursor}`, text: text.slice(cursor) });
    return out;
  }, [text, findings]);

  return (
    <p className="leading-8 text-[15px] text-slate-800">
      {segments.map((seg) =>
        seg.finding ? (
          <mark
            key={seg.key}
            id={`mark-${seg.key}`}
            onClick={() => onPick(seg.finding!)}
            className={`cursor-pointer rounded px-0.5 underline decoration-2 underline-offset-4 ${SEVERITY_MARK[seg.finding.severity]}`}
            title={seg.finding.suggestion}
          >
            {seg.text}
            <sup className="ml-0.5 text-[10px] font-bold text-slate-600">
              {seg.finding.severity}
            </sup>
          </mark>
        ) : (
          <span key={seg.key}>{seg.text}</span>
        )
      )}
    </p>
  );
}

function FindingCard({ f, active }: { f: Finding; active: boolean }) {
  const [evidence, setEvidence] = useState<EvidenceDetail | null>(null);
  const [evidenceBusy, setEvidenceBusy] = useState(false);
  const [evidenceError, setEvidenceError] = useState("");
  const canVerify = Boolean(f.basis && f.basis_kind);

  const toggleEvidence = async () => {
    if (!canVerify) return;
    if (evidence) {
      setEvidence(null);
      return;
    }
    setEvidenceBusy(true);
    setEvidenceError("");
    try {
      setEvidence(await api.evidence(f.basis_kind as string, f.basis as string));
    } catch (err) {
      setEvidenceError(err instanceof Error ? err.message : "依据读取失败");
    } finally {
      setEvidenceBusy(false);
    }
  };

  return (
    <div
      id={`card-${f.finding_id}`}
      className={`scroll-mt-24 rounded-xl border p-3 transition-shadow ${SEVERITY_COLOR[f.severity]} ${
        active ? "ring-2 ring-slate-400 shadow-md" : ""
      }`}
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded-md bg-white/70 px-1.5 py-0.5 font-bold">
          {f.finding_id} · {SEVERITY_LABEL[f.severity]}
        </span>
        <span className="rounded-md bg-white/70 px-1.5 py-0.5">{f.category}</span>
        <span className="rounded-md bg-white/70 px-1.5 py-0.5">
          段 {f.para_idx + 1}
        </span>
        {f.source === "rule" && f.replace_with && (
          <span className="rounded-md bg-emerald-100 px-1.5 py-0.5 text-emerald-700">
            可自动修正 → {f.replace_with}
          </span>
        )}
        {f.rule_id === "FMT-009" && (
          <span className="rounded-md bg-emerald-100 px-1.5 py-0.5 text-emerald-700">
            可自动修正（半角）
          </span>
        )}
        <span className="ml-auto rounded-md bg-white/70 px-1.5 py-0.5">
          {f.source === "rule" ? "规则引擎" : f.source === "agent" ? "复审Agent" : "LLM审校"}
        </span>
      </div>
      <p className="mt-2 text-sm font-semibold text-slate-900">「{f.text}」</p>
      <p className="mt-1 text-sm text-slate-700">建议：{f.suggestion}</p>
      {f.basis_quote && (
        <div className="mt-2 rounded-lg bg-white/60 px-2 py-1.5 text-xs leading-5 text-slate-600">
          <p>
            <span className="font-semibold text-slate-700">依据：</span>
            {f.basis_quote}
          </p>
          {canVerify && (
            <button
              type="button"
              onClick={() => void toggleEvidence()}
              disabled={evidenceBusy}
              className="mt-1 rounded-md border border-slate-300 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
            >
              {evidenceBusy ? "读取中…" : evidence ? "收起依据" : "核对依据"}
            </button>
          )}
          {evidenceError && (
            <p className="mt-1 text-[11px] text-red-600">{evidenceError}</p>
          )}
          {evidence && (
            <div className="mt-1.5 rounded-md border border-slate-200 bg-white px-2 py-1.5">
              <p className="font-semibold text-slate-700">
                {evidence.id} · {evidence.title}
              </p>
              <p className="mt-0.5 text-slate-600">{evidence.text}</p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                出处：{evidence.source}
              </p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function downloadText(filename: string, content: string) {
  const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function SeverityBars({ bySeverity }: { bySeverity: Record<string, number> }) {
  const total = Math.max(1, (bySeverity["A"] ?? 0) + (bySeverity["B"] ?? 0) + (bySeverity["C"] ?? 0));
  const rows: { key: Severity; label: string; color: string; n: number }[] = [
    { key: "A", label: "重大", color: "bg-red-500", n: bySeverity["A"] ?? 0 },
    { key: "B", label: "一般", color: "bg-amber-500", n: bySeverity["B"] ?? 0 },
    { key: "C", label: "提示", color: "bg-sky-500", n: bySeverity["C"] ?? 0 },
  ];
  return (
    <div className="mt-2 space-y-1.5">
      {rows.map((r) => (
        <div key={r.key} className="flex items-center gap-2 text-[11px] text-slate-500">
          <span className="w-8">{r.label}</span>
          <div className="h-2 flex-1 overflow-hidden rounded-full bg-slate-100">
            <div
              className={`h-full rounded-full ${r.color}`}
              style={{ width: `${(r.n / total) * 100}%` }}
            />
          </div>
          <span className="w-5 text-right font-semibold text-slate-700">{r.n}</span>
        </div>
      ))}
    </div>
  );
}

function Toast({ message }: { message: string }) {
  return (
    <div className="no-print fixed bottom-6 right-6 z-50 rounded-xl border border-emerald-300 bg-emerald-50 px-4 py-2.5 text-sm font-medium text-emerald-700 shadow-lg">
      {message}
    </div>
  );
}

const SEV_FILTERS: { key: "all" | Severity; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "A", label: "重大" },
  { key: "B", label: "一般" },
  { key: "C", label: "提示" },
];

type ChatMsg = { role: "user" | "assistant"; content: string; basis?: string[] };

function ChatBox({ report }: { report: Report }) {
  const chatKey = `qingyuan_chat_${report.report_id}`;
  const [messages, setMessages] = useState<ChatMsg[]>(() => {
    try {
      const raw = localStorage.getItem(chatKey);
      return raw ? (JSON.parse(raw) as ChatMsg[]) : [];
    } catch {
      return [];
    }
  });
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  // 问答历史按报告持久化（刷新不丢）
  useEffect(() => {
    try {
      localStorage.setItem(chatKey, JSON.stringify(messages.slice(-50)));
    } catch {
      /* ignore */
    }
  }, [messages, chatKey]);
  const send = async () => {
    const q = input.trim();
    if (!q || busy) return;
    setInput("");
    setBusy(true);
    const history = messages.slice(-8).map((m) => ({ role: m.role, content: m.content }));
    setMessages((prev) => [...prev, { role: "user", content: q }]);
    try {
      const r = await api.chatWithReport(report.report_id, q, history);
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: r.answer, basis: r.basis_ids },
      ]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: err instanceof Error ? `问答失败：${err.message}` : "问答失败，请重试",
        },
      ]);
    } finally {
      setBusy(false);
      window.setTimeout(
        () => listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" }),
        30
      );
    }
  };
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
      <h3 className="text-sm font-bold text-slate-800">
        审校问答
        <span className="ml-2 text-[11px] font-normal text-slate-400">
          基于报告与规范语料回答，仅引用可溯源依据
        </span>
      </h3>
      {messages.length > 0 && (
        <div ref={listRef} className="mt-3 max-h-64 space-y-2.5 overflow-y-auto pr-1">
          {messages.map((m, i) => (
            <div
              key={i}
              className={`rounded-xl px-3 py-2 text-sm leading-6 ${
                m.role === "user"
                  ? "ml-8 bg-sky-50 text-slate-800"
                  : "mr-2 bg-slate-50 text-slate-700"
              }`}
            >
              {m.content}
              {m.basis && m.basis.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {m.basis.map((b) => (
                    <span
                      key={b}
                      className="rounded bg-white px-1.5 py-0.5 text-[10px] text-slate-500"
                    >
                      依据 {b}
                    </span>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
        className="mt-3 flex gap-2"
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="问：为什么报「南朝鲜」？我可以怎么改？"
          className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:border-sky-500 focus:outline-none"
        />
        <button
          disabled={busy || !input.trim()}
          className="shrink-0 rounded-xl bg-slate-800 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-700 disabled:opacity-40"
        >
          {busy ? "思考中…" : "提问"}
        </button>
      </form>
    </div>
  );
}

export function ReportView({
  report,
  activeId,
  onPick,
}: {
  report: Report;
  activeId: string | null;
  onPick: (f: Finding) => void;
}) {
  const s = report.stats;
  const [sevFilter, setSevFilter] = useState<"all" | Severity>("all");
  const [toast, setToast] = useState("");
  const [exporting, setExporting] = useState<"" | "report" | "revised">("");
  const [exportFmt, setExportFmt] = useState<"md" | "docx">("docx");
  const toastTimer = useRef<number | null>(null);
  const showToast = (msg: string) => {
    setToast(msg);
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(""), 2800);
  };
  const rank: Record<Severity, number> = { A: 0, B: 1, C: 2 };
  const ordered = [...report.findings]
    .filter((f) => sevFilter === "all" || f.severity === sevFilter)
    .sort(
      (a, b) => rank[a.severity] - rank[b.severity] || a.para_idx - b.para_idx || a.start - b.start
    );
  const doExport = async (kind: "report" | "revised") => {
    setExporting(kind);
    try {
      if (kind === "report") {
        if (exportFmt === "docx") {
          await api.downloadExport(report.report_id, "docx");
          showToast("报告 docx 已导出");
        } else {
          await api.downloadExport(report.report_id, "md");
          showToast(`报告已导出（差错 ${s.findings_total} 处）`);
        }
      } else {
        if (exportFmt === "docx") {
          await api.downloadRevised(report.report_id, "docx");
          showToast(`自动修正稿 docx 已导出（修正 ${s.auto_fixable} 处，红色标注）`);
        } else {
          const rev = await api.revisedReport(report.report_id);
          downloadText(rev.filename, rev.content);
          showToast(
            `自动修正稿已导出（自动修正 ${rev.applied} 处，另 ${Math.max(0, s.findings_total)} 处建议待人工确认）`
          );
        }
      }
    } catch {
      showToast("导出失败，请重试");
    } finally {
      setExporting("");
    }
  };
  return (
    <div className="grid gap-5 lg:grid-cols-[1.4fr_1fr]">
      {toast && <Toast message={toast} />}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h2 className="text-lg font-bold text-slate-900">
              {report.title || report.filename}
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              {report.filename} · {report.created_at} · 模式{" "}
              {report.llm_mode === "degraded"
                ? "降级（配额耗尽，仅规则）"
                : report.llm_mode === "offline"
                  ? "离线（仅规则）"
                  : "LLM"}{" "}
              · LLM 调用{" "}
              {s.llm_calls} 次 · 耗时 {s.elapsed_ms} ms{report.cached ? " · 缓存命中" : ""}
            </p>
            {s.truncated && (
              <p className="mt-1 rounded-md border border-amber-200 bg-amber-50 px-2 py-1 text-xs text-amber-700">
                覆盖提示：原文 {s.input_paragraphs ?? "?"} 段 / {s.input_chars ?? "?"} 字，实际审校{" "}
                {s.reviewed_paragraphs ?? "?"} 段 / {s.reviewed_chars ?? "?"} 字（覆盖率{" "}
                {Math.round((s.coverage ?? 0) * 100)}%；丢弃 {s.truncated_paragraphs ?? 0} 段，
                截去 {s.truncated_chars ?? 0} 字）
              </p>
            )}
          </div>
          <div className="no-print flex flex-wrap items-center gap-2">
            <select
              value={exportFmt}
              onChange={(e) => setExportFmt(e.target.value as "md" | "docx")}
              className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-600"
              title="选择导出格式：docx 含彩色批注与修正红色标注"
            >
              <option value="docx">docx</option>
              <option value="md">md / txt</option>
            </select>
            <button
              disabled={exporting !== ""}
              onClick={() => void doExport("report")}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              {exporting === "report" ? "导出中…" : "导出报告"}
            </button>
            <button
              disabled={exporting !== ""}
              onClick={() => void doExport("revised")}
              className="rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-sm font-medium text-emerald-700 hover:bg-emerald-100 disabled:opacity-50"
              title="自动应用词形替换与全角数字转换等确定性修正；docx 中修正处以红色标注；语义类建议仍需人工确认"
            >
              {exporting === "revised" ? "导出中…" : "导出自动修正稿"}
            </button>
          </div>
        </div>
        <div className="space-y-4">
          {report.paragraphs.map((p) => (
            <div key={p.para_idx}>
              <p className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                P{p.para_idx + 1}
                {p.is_title ? " · 标题" : ""}
              </p>
              <AnnotatedParagraph
                text={p.text}
                findings={report.findings.filter((f) => f.para_idx === p.para_idx)}
                onPick={onPick}
              />
            </div>
          ))}
        </div>
      </section>
      <section className="space-y-3">
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="grid grid-cols-2 gap-2 text-center sm:grid-cols-4">
            <div className="rounded-xl bg-slate-50 p-2">
              <div className="text-xl font-bold text-slate-800">{s.findings_total}</div>
              <div className="text-xs text-slate-500">差错合计</div>
            </div>
            <div className="rounded-xl bg-red-50 p-2">
              <div className="text-xl font-bold text-red-600">{s.by_severity["A"] ?? 0}</div>
              <div className="text-xs text-slate-500">重大</div>
            </div>
            <div className="rounded-xl bg-amber-50 p-2">
              <div className="text-xl font-bold text-amber-600">{s.by_severity["B"] ?? 0}</div>
              <div className="text-xs text-slate-500">一般</div>
            </div>
            <div className="rounded-xl bg-sky-50 p-2">
              <div className="text-xl font-bold text-sky-600">{s.by_severity["C"] ?? 0}</div>
              <div className="text-xs text-slate-500">提示</div>
            </div>
          </div>
          <SeverityBars bySeverity={s.by_severity} />
          <p className="mt-3 text-[11px] leading-5 text-slate-500">
            护栏豁免 {s.guard_suppressed} 处（引述/教学语境不报）；可自动修正{" "}
              {s.auto_fixable} 处（见绿色标记）。依据可验证率{" "}
              {Math.round((s.basis_coverage ?? 0) * 100)}%
              （有出处引文且可定位依据的差错占比）。
            </p>
          {s.llm_failed_paragraphs > 0 && (
            <p className="mt-1 text-[11px] font-medium text-amber-600">
              ⚠ 有 {s.llm_failed_paragraphs} 个段落 LLM 审校失败已跳过，建议重新审校
            </p>
          )}
          {report.agent_trajectory.length > 0 && (
            <details className="mt-3 rounded-lg bg-slate-50 p-2 text-[11px] text-slate-600">
              <summary className="cursor-pointer font-semibold text-slate-700">
                复审 Agent 工具轨迹（{report.agent_trajectory.length} 次调用，可审计）
              </summary>
              <ol className="mt-1.5 list-decimal space-y-1 pl-5">
                {report.agent_trajectory.map((t, i) => (
                  <li key={i}>
                    <code className="rounded bg-white px-1 py-0.5">{t.tool}</code>
                    {typeof t.args?.query === "string" && `：${t.args.query as string}`}
                    {typeof t.args?.term === "string" && `：${t.args.term as string}`}
                  </li>
                ))}
              </ol>
            </details>
          )}
        </div>
        <div className="no-print flex flex-wrap gap-1.5">
          {SEV_FILTERS.map((opt) => {
            const n =
              opt.key === "all"
                ? report.findings.length
                : report.findings.filter((f) => f.severity === opt.key).length;
            return (
              <button
                key={opt.key}
                onClick={() => setSevFilter(opt.key)}
                className={`rounded-full border px-3 py-1 text-xs font-medium ${
                  sevFilter === opt.key
                    ? "border-sky-500 bg-sky-600 text-white"
                    : "border-slate-300 bg-white text-slate-600 hover:border-sky-400"
                }`}
              >
                {opt.label}（{n}）
              </button>
            );
          })}
        </div>
        {ordered.length === 0 && (
          <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-6 text-center text-emerald-700">
            该级别未检出差错（建议仍作人工复核）
          </div>
        )}
        {ordered.map((f) => (
          <FindingCard key={f.finding_id} f={f} active={activeId === f.finding_id} />
        ))}
        <ChatBox report={report} />
      </section>
    </div>
  );
}
