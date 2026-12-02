import { useCallback, useEffect, useState } from "react";
import { ApiError, api, clearSessionToken, getSessionToken } from "./api";
import { ReportView } from "./components";
import { AboutScreen } from "./screens/AboutScreen";
import { BatchPanel } from "./screens/BatchPanel";
import { CorpusScreen } from "./screens/CorpusScreen";
import { GateScreen } from "./screens/GateScreen";
import { UploadScreen } from "./screens/UploadScreen";
import type { RecentInfo, Tab } from "./screens/types";
import type { Finding, Meta, Report, SampleInfo } from "./types";
import { useReviewJobs } from "./useReviewJobs";

const RECENT_KEY = "qingyuan_recent_report";

function loadRecent(): RecentInfo | null {
  try {
    const raw = localStorage.getItem(RECENT_KEY);
    return raw ? (JSON.parse(raw) as RecentInfo) : null;
  } catch {
    return null;
  }
}

export default function App() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [samples, setSamples] = useState<SampleInfo[]>([]);
  const [tab, setTab] = useState<Tab>("review");
  const [report, setReport] = useState<Report | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [gated, setGated] = useState(false);
  const [recent, setRecent] = useState<RecentInfo | null>(loadRecent);

  const loadMeta = useCallback(async () => {
    try {
      const m = await api.meta();
      setMeta(m);
      if (!m.gate_enabled) setGated(false);
      const s = await api.samples();
      setSamples(s.samples);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearSessionToken();
        setGated(true);
      }
    }
  }, []);

  useEffect(() => {
    if (!gated) void loadMeta();
  }, [gated, loadMeta]);

  const openReport = useCallback(async (reportId: string, signal?: AbortSignal) => {
    const r = await api.report(reportId, signal);
    setReport(r);
    setActiveId(null);
    const info: RecentInfo = {
      report_id: r.report_id,
      filename: r.filename,
      title: r.title,
      time: r.created_at,
    };
    setRecent(info);
    localStorage.setItem(RECENT_KEY, JSON.stringify(info));
  }, []);

  const onAuthError = useCallback(() => {
    clearSessionToken();
    setGated(true);
  }, []);

  const jobs = useReviewJobs({
    asyncJobs: Boolean(meta?.async_jobs),
    onOpenReport: openReport,
    onAuthError,
  });

  const pick = useCallback((f: Finding) => {
    setActiveId(f.finding_id);
    // 等一帧让高亮/卡片态渲染完成，再平滑滚动到对应卡片（修复滚动断裂）
    window.setTimeout(() => {
      document
        .getElementById(`card-${f.finding_id}`)
        ?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 60);
  }, []);

  // URL ?report=<id> 直开报告（分享/收藏友好）
  useEffect(() => {
    const rid = new URLSearchParams(window.location.search).get("report");
    if (!rid) return;
    window.history.replaceState(null, "", window.location.pathname);
    openReport(rid).catch((err) => {
      if (err instanceof ApiError && err.status === 401) {
        clearSessionToken();
        setGated(true);
        return;
      }
      jobs.setError(err instanceof Error ? err.message : "报告打开失败");
    });
  }, [openReport]);

  if (gated && !getSessionToken()) return <GateScreen onPass={() => setGated(false)} />;

  return (
    <div className="min-h-screen bg-slate-100">
      <header className="sticky top-0 z-10 border-b border-slate-200 bg-white/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-sky-500 to-blue-600 font-serif text-lg font-bold text-white shadow-sm">
              清
            </div>
            <div className="flex items-baseline gap-2">
              <span className="text-lg font-black tracking-tight text-slate-900 sm:text-xl">
                清源审校
              </span>
              <span className="hidden text-xs text-slate-500 sm:inline">
                可溯源智能审校 Agent
              </span>
            </div>
          </div>
          <nav className="ml-auto flex flex-wrap gap-1 text-xs sm:text-sm">
            {(
              [
                ["review", "稿件审校"],
                ["corpus", "语料检索"],
                ["about", "说明"],
              ] as [Tab, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                onClick={() => setTab(key)}
                aria-current={tab === key ? "page" : undefined}
                className={`rounded-lg px-2.5 py-1.5 font-medium sm:px-3 ${
                  tab === key
                    ? "bg-sky-600 text-white"
                    : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                {label}
              </button>
            ))}
          </nav>
          {meta?.gate_enabled && (
            <button
              onClick={() => {
                clearSessionToken();
                setGated(true);
              }}
              className="text-xs text-slate-400 hover:text-slate-600"
            >
              退出
            </button>
          )}
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-5 px-4 py-6">
        {jobs.error && (
          <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            {jobs.error}
          </div>
        )}
        {tab === "review" && (
          <>
            {!report && (
              <>
                <UploadScreen
                  meta={meta}
                  samples={samples}
                  busy={jobs.busy}
                  recent={recent}
                  onFile={(f) =>
                    void jobs.run(
                      (signal) => api.analyzeFile(f, signal),
                      (signal) => api.analyzeFileAsync(f, signal)
                    )
                  }
                  onSample={(id) =>
                    void jobs.run(
                      (signal) => api.analyzeSample(id, signal),
                      (signal) => api.analyzeSampleAsync(id, signal)
                    )
                  }
                  onOpenRecent={() => {
                    if (recent)
                      void openReport(recent.report_id).catch(() =>
                        jobs.setError("上次报告已过期，请重新审校")
                      );
                  }}
                />
                <BatchPanel
                  busy={jobs.busy}
                  items={jobs.batchItems}
                  onFiles={(files) => void jobs.runBatch(files)}
                  onOpen={(rid) => void openReport(rid)}
                />
              </>
            )}
            {jobs.busy && (
              <div className="flex flex-wrap items-center justify-center gap-3 rounded-xl border border-sky-200 bg-sky-50 p-4 text-sm text-sky-700">
                <span className="animate-pulse">
                  正在审校：解析 → 规则引擎 → 语料检索 → LLM 逐段审校 → 一致性核查 → 复审
                  Agent → 融合分级…（已进行 {jobs.elapsed} 秒
                  {jobs.jobStage ? ` · ${jobs.jobStage} ${jobs.jobProgress}%` : ""}）
                </span>
                <button
                  type="button"
                  onClick={jobs.cancelBusy}
                  className="rounded-lg border border-sky-300 bg-white px-3 py-1 text-xs font-medium text-sky-700 hover:bg-sky-100"
                >
                  取消
                </button>
              </div>
            )}
            {report && (
              <>
                <button
                  onClick={() => setReport(null)}
                  className="text-sm font-medium text-sky-700 hover:underline"
                >
                  ← 审校新稿件
                </button>
                <ReportView report={report} activeId={activeId} onPick={pick} />
              </>
            )}
          </>
        )}
        {tab === "corpus" && <CorpusScreen />}
        {tab === "about" && <AboutScreen meta={meta} />}
      </main>

      <footer className="pb-8 pt-4 text-center text-[11px] text-slate-400">
        清源审校 · 第二届全国人工智能应用创新大赛 人民数据 OPC 创业专项赛参赛作品 ·
        差错全量溯源，最终以人工审校为准
      </footer>
    </div>
  );
}
