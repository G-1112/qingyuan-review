import { useRef, useState } from "react";
import type { Meta, SampleInfo } from "../types";
import type { RecentInfo } from "./types";

export function UploadScreen({
  meta,
  samples,
  busy,
  recent,
  onFile,
  onSample,
  onOpenRecent,
}: {
  meta: Meta | null;
  samples: SampleInfo[];
  busy: boolean;
  recent: RecentInfo | null;
  onFile: (f: File) => void;
  onSample: (id: string) => void;
  onOpenRecent: () => void;
}) {
  const [drag, setDrag] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setDrag(true);
      }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDrag(false);
        const f = e.dataTransfer.files?.[0];
        if (f) onFile(f);
      }}
      className={`rounded-2xl border-2 border-dashed bg-white p-8 text-center shadow-sm transition-colors sm:p-10 ${
        drag ? "border-sky-500 bg-sky-50" : "border-slate-300"
      }`}
    >
      <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-sky-500 to-blue-600 text-3xl font-serif font-bold text-white shadow-md">
        清
      </div>
      <h2 className="mt-4 text-2xl font-bold text-slate-900">
        上传稿件，开始可溯源审校
      </h2>
      <p className="mt-1.5 text-sm text-slate-500">
        支持 .docx / .pdf / .txt / .md，单篇建议 ≤3000 字
      </p>
      <input
        ref={inputRef}
        type="file"
        accept=".docx,.pdf,.txt,.md,.markdown"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
        }}
      />
      <button
        disabled={busy}
        onClick={() => inputRef.current?.click()}
        className="mt-5 rounded-xl bg-sky-600 px-6 py-2.5 text-sm font-semibold text-white shadow hover:bg-sky-700 disabled:opacity-50"
      >
        {busy ? "审校中…" : "选择文件"}
      </button>
      {recent && (
        <div className="no-print mt-5 border-t border-slate-100 pt-4">
          <button
            disabled={busy}
            onClick={onOpenRecent}
            className="rounded-full border border-sky-300 bg-sky-50 px-4 py-1.5 text-xs font-medium text-sky-700 hover:bg-sky-100 disabled:opacity-50"
          >
            ↩ 继续查看上次报告：{recent.title || recent.filename}
          </button>
        </div>
      )}
      {samples.length > 0 && (
        <div className="mt-5 border-t border-slate-100 pt-4">
          <p className="text-xs font-semibold text-slate-500">或使用内置演示样例：</p>
          <div className="mt-2 flex flex-wrap justify-center gap-2">
            {samples.map((s) => (
              <button
                key={s.id}
                disabled={busy}
                onClick={() => onSample(s.id)}
                className="rounded-full border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:border-sky-400 hover:bg-sky-50 hover:text-sky-600 disabled:opacity-50"
              >
                📄 {s.id}
              </button>
            ))}
          </div>
        </div>
      )}
      {meta && (
        <p className="mt-6 text-[11px] text-slate-400">
          引擎：{meta.llm_mode === "llm" ? `LLM 审校已启用（${meta.llm_model}）` : "离线模式（仅规则引擎）"} ·
          语料库 {meta.corpus_size} 条 · 词库 {meta.lexicon_size} 条
        </p>
      )}
    </div>
  );
}
