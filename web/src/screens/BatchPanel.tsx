import { useRef } from "react";
import type { BatchItem } from "./types";

export function BatchPanel({
  busy,
  items,
  onFiles,
  onOpen,
}: {
  busy: boolean;
  items: BatchItem[];
  onFiles: (files: File[]) => void;
  onOpen: (reportId: string) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const doneCount = items.filter((i) => i.state === "done").length;
  const errorCount = items.filter((i) => i.state === "error").length;
  const terminal = items.filter((i) => i.state === "done" || i.state === "error").length;
  const totalFindings = items.reduce((s, i) => s + (i.findings ?? 0), 0);
  const totalA = items.reduce((s, i) => s + (i.sevA ?? 0), 0);
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-bold text-slate-800">
          批量审校
          <span className="ml-2 text-[11px] font-normal text-slate-400">
            一次提交多份稿件（≤10 个），逐篇顺序审校
          </span>
        </h3>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".docx,.pdf,.txt,.md,.markdown"
          className="hidden"
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            if (files.length) onFiles(files);
            e.target.value = "";
          }}
        />
        <button
          disabled={busy}
          onClick={() => inputRef.current?.click()}
          className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          选择多个文件
        </button>
      </div>
      {items.length > 0 && (
        <div className="mt-3 space-y-1.5">
          {items.map((it, i) => (
            <div
              key={i}
              className="flex flex-wrap items-center gap-2 rounded-lg bg-slate-50 px-3 py-2 text-sm"
            >
              <span
                className={
                  it.state === "done"
                    ? "text-emerald-600"
                    : it.state === "error"
                      ? "text-red-600"
                      : it.state === "running"
                        ? "animate-pulse text-sky-600"
                        : "text-slate-400"
                }
              >
                {it.state === "done"
                  ? "✓"
                  : it.state === "error"
                    ? "✗"
                    : it.state === "running"
                      ? "⟳"
                      : "…"}
              </span>
              <span className="font-medium text-slate-700">{it.name}</span>
              {it.state === "done" && (
                <>
                  <span className="text-xs text-slate-500">
                    差错 {it.findings} 处（A {it.sevA}）
                  </span>
                  <button
                    onClick={() => it.report_id && onOpen(it.report_id)}
                    className="ml-auto rounded-md border border-sky-300 px-2 py-0.5 text-xs font-medium text-sky-600 hover:bg-sky-50"
                  >
                    查看报告
                  </button>
                </>
              )}
              {it.state === "error" && (
                <span className="text-xs text-red-500">{it.detail}</span>
              )}
            </div>
          ))}
          {items.length > 0 && terminal === items.length && (
            <p
              className={
                errorCount
                  ? "rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-700"
                  : "rounded-lg bg-emerald-50 px-3 py-2 text-xs text-emerald-700"
              }
            >
              批量结束：{doneCount} 篇完成{errorCount ? `、${errorCount} 篇失败` : ""}，合计差错{" "}
              {totalFindings} 处（其中 A 级 {totalA} 处）
            </p>
          )}
        </div>
      )}
    </div>
  );
}
