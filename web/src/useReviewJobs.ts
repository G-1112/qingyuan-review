/**
 * 审校任务状态机：同步/异步单篇、异步批量、取消、退避轮询与 401 处理。
 * 从 App.tsx 抽出，组件只负责渲染；所有 job 状态集中在这里，便于测试。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "./api";
import type { BatchItem } from "./screens/types";

type OpenReport = (reportId: string, signal?: AbortSignal) => Promise<void>;

async function watchOrPoll(
  jobId: string,
  onJob: (job: import("./types").JobStatus) => void,
  signal: AbortSignal
) {
  try {
    return await api.watchJob(jobId, onJob, signal);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) throw err;
    if (signal.aborted) throw err;
  }
  let delay = 300;
  for (;;) {
    const job = await api.job(jobId, signal);
    onJob(job);
    if (["done", "partial", "error", "cancelled"].includes(job.status)) return job;
    await new Promise((resolve) => setTimeout(resolve, delay));
    delay = Math.min(1500, Math.round(delay * 1.4));
  }
}

export function useReviewJobs({
  asyncJobs,
  onOpenReport,
  onAuthError,
}: {
  asyncJobs: boolean;
  onOpenReport: OpenReport;
  onAuthError: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState("");
  const [batchItems, setBatchItems] = useState<BatchItem[]>([]);
  const [jobStage, setJobStage] = useState("");
  const [jobProgress, setJobProgress] = useState(0);
  const abortRef = useRef<AbortController | null>(null);
  const jobIdRef = useRef<string>("");

  useEffect(() => {
    if (!busy) return;
    setElapsed(0);
    const t = window.setInterval(() => setElapsed((v) => v + 1), 1000);
    return () => window.clearInterval(t);
  }, [busy]);

  const cancelBusy = useCallback(() => {
    const jobId = jobIdRef.current;
    if (jobId) void api.cancelJob(jobId).catch(() => undefined);
    abortRef.current?.abort();
    abortRef.current = null;
    jobIdRef.current = "";
    setBusy(false);
  }, []);

  const run = useCallback(
    async (
      fn: (signal: AbortSignal) => Promise<{ report_id: string }>,
      startAsync?: (signal: AbortSignal) => Promise<{ job_id: string }>
    ) => {
      const controller = new AbortController();
      abortRef.current = controller;
      setBusy(true);
      setError("");
      setJobStage("");
      setJobProgress(0);
      try {
        let report_id = "";
        if (asyncJobs && startAsync) {
          try {
            const { job_id } = await startAsync(controller.signal);
            jobIdRef.current = job_id;
            const job = await watchOrPoll(
              job_id,
              (j) => {
                setJobStage(j.stage);
                setJobProgress(j.progress);
              },
              controller.signal
            );
            if (job.status === "done") {
              report_id = job.report_id;
            } else if (job.status === "error") {
              throw new Error(job.error || "审校失败");
            } else {
              return;
            }
          } catch (err) {
            if (err instanceof ApiError && (err.status === 404 || err.status === 405)) {
              report_id = (await fn(controller.signal)).report_id;
            } else {
              throw err;
            }
          }
        } else {
          report_id = (await fn(controller.signal)).report_id;
        }
        await onOpenReport(report_id, controller.signal);
      } catch (err) {
        const aborted =
          err instanceof ApiError && (err.status === 0 || controller.signal.aborted);
        if (aborted) return;
        if (err instanceof ApiError && err.status === 401) {
          onAuthError();
          return;
        }
        setError(err instanceof Error ? err.message : "审校失败");
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
        jobIdRef.current = "";
        setBusy(false);
      }
    },
    [asyncJobs, onAuthError, onOpenReport]
  );

  const runBatch = useCallback(
    async (files: File[]) => {
      const picked = files.slice(0, 10);
      const controller = new AbortController();
      abortRef.current = controller;
      setBatchItems(picked.map((f) => ({ name: f.name, state: "pending" })));
      setBusy(true);
      setError("");
      setJobStage("");
      setJobProgress(0);

      const runSequential = async () => {
        for (let i = 0; i < picked.length; i++) {
          if (controller.signal.aborted) break;
          setBatchItems((prev) =>
            prev.map((it, idx) => (idx === i ? { ...it, state: "running" } : it))
          );
          try {
            const { report_id } = await api.analyzeFile(picked[i], controller.signal);
            const r = await api.report(report_id, controller.signal);
            setBatchItems((prev) =>
              prev.map((it, idx) =>
                idx === i
                  ? {
                      ...it,
                      state: "done",
                      findings: r.stats.findings_total,
                      sevA: r.stats.by_severity["A"] ?? 0,
                      report_id,
                    }
                  : it
              )
            );
          } catch (err) {
            const aborted =
              err instanceof ApiError && (err.status === 0 || controller.signal.aborted);
            setBatchItems((prev) =>
              prev.map((it, idx) =>
                idx === i
                  ? {
                      ...it,
                      state: "error",
                      detail: aborted
                        ? "已取消"
                        : err instanceof Error
                          ? err.message
                          : "审校失败",
                    }
                  : it
              )
            );
            if (aborted) break;
            if (err instanceof ApiError && err.status === 401) {
              onAuthError();
              break;
            }
          }
        }
      };

      try {
        if (asyncJobs) {
          try {
            const { job_id } = await api.analyzeBatchAsync(picked, controller.signal);
            jobIdRef.current = job_id;
            const job = await watchOrPoll(
              job_id,
              (j) => {
                setJobStage(j.stage);
                setJobProgress(j.progress);
                if (j.items) {
                  setBatchItems(
                    j.items.map((it) => ({
                      name: it.filename,
                      state:
                        it.status === "done"
                          ? "done"
                          : it.status === "error" || it.status === "cancelled"
                            ? "error"
                            : it.status === "running"
                              ? "running"
                              : "pending",
                      findings: it.findings,
                      sevA: it.sevA,
                      report_id: it.report_id,
                      detail:
                        it.error || (it.status === "cancelled" ? "已取消" : undefined),
                    }))
                  );
                }
              },
              controller.signal
            );
            // partial 视为正常结束：逐项错误已在 batchItems 中呈现
            if (job.status === "done" || job.status === "partial") return;
            if (job.status === "error") throw new Error(job.error || "批量审校失败");
            return;
          } catch (err) {
            if (!(err instanceof ApiError && (err.status === 404 || err.status === 405))) {
              throw err;
            }
          }
        }
        await runSequential();
      } catch (err) {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.status === 401) {
          onAuthError();
          return;
        }
        setError(err instanceof Error ? err.message : "批量审校失败");
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
        jobIdRef.current = "";
        setBusy(false);
      }
    },
    [asyncJobs, onAuthError]
  );

  return {
    busy,
    elapsed,
    error,
    setError,
    batchItems,
    jobStage,
    jobProgress,
    run,
    runBatch,
    cancelBusy,
  };
}
